"""Stream one investigation or a follow-up question as AG-UI events.

The live server wraps the real gateway. Tests pass a scripted source instead.
solve_case itself is not modified. Trace lines go to a separate file.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

from ag_ui.core import (
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder

from student_agent.cases import CASE_ID_PATTERN
from student_agent.contracts import Contracts
from student_agent.resilience import ResilientGateway, RetryPolicy
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

Solver = Callable[[dict[str, Any], Any, Any], Awaitable[dict[str, Any]]]
GatewayFactory = Callable[[], AbstractAsyncContextManager[Any]]
REQUIRED_TRACE = (
    "case_received",
    "task_assigned",
    "handoff",
    "verification_completed",
    "case_finalized",
)


class ObservingSource:
    """One TOOL_CALL_* sequence per attempt. The result carries only a short summary."""

    def __init__(self, inner: Any, emit: Callable[[Any], None]) -> None:
        self._inner = inner
        self._emit = emit
        self._serial = 0
        self._attempts: dict[str, int] = {}

    async def list_tools(self) -> list[str]:
        return await self._inner.list_tools()

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        self._serial += 1
        call_id = f"call_{self._serial}"
        key = tool_name + "\n" + case_id
        attempt = self._attempts.get(key, 0) + 1
        self._attempts[key] = attempt
        self._emit(ToolCallStartEvent(tool_call_id=call_id, tool_call_name=tool_name))
        self._emit(ToolCallArgsEvent(
            tool_call_id=call_id,
            delta=json.dumps({"tool": tool_name, "attempt": attempt}, ensure_ascii=False),
        ))
        self._emit(ToolCallEndEvent(tool_call_id=call_id))
        try:
            evidence = await self._inner.call(tool_name, case_id=case_id, **arguments)
        except Exception as exc:
            self._emit(ToolCallResultEvent(
                tool_call_id=call_id,
                message_id=f"tool-{call_id}",
                content=json.dumps({
                    "evidence_ref": None,
                    "domain": None,
                    "found": False,
                    "error": type(exc).__name__,
                }),
            ))
            raise
        data = evidence.get("data") if isinstance(evidence, dict) else None
        found = True
        if isinstance(data, dict):
            found = data.get("found", True) is not False
        summary = {
            "evidence_ref": evidence.get("evidence_ref") if isinstance(evidence, dict) else None,
            "domain": evidence.get("domain") if isinstance(evidence, dict) else None,
            "found": found,
        }
        self._emit(ToolCallResultEvent(
            tool_call_id=call_id,
            message_id=f"tool-{call_id}",
            content=json.dumps(summary),
        ))
        return evidence


class ObservingTrace:
    """Write the normal trace, then project the event into the AG-UI state."""

    def __init__(self, writer: TraceWriter, emit: Callable[[Any], None]) -> None:
        self._writer = writer
        self._emit = emit

    def emit(self, **kwargs: Any) -> dict[str, Any]:
        event = self._writer.emit(**kwargs)
        summary = {
            "event_type": event["event_type"],
            "actor": event["actor"],
            "decision_code": event.get("decision_code"),
            "tool_name": event.get("tool_name"),
            "occurred_at": event["occurred_at"],
        }
        self._emit(StateDeltaEvent(delta=[{
            "op": "add", "path": "/timeline/-", "value": summary,
        }]))
        if event["event_type"] == "task_assigned":
            self._emit(StepStartedEvent(step_name=str(event.get("target") or event["actor"])))
        elif event["event_type"] == "handoff":
            self._emit(StepFinishedEvent(step_name=str(event["actor"])))
        return event


def answer_from_output(output: dict[str, Any] | None, question: str) -> str:
    """Answer only from the saved investigation. No model call."""
    if not output:
        return "Chưa có kết quả điều tra trong phiên này. Hãy chạy một case_id trước."
    assessment = output.get("assessment") or {}
    money = output.get("financial_resolution") or {}
    parties = (output.get("root_cause_analysis") or {}).get("responsible_parties") or []
    text = question.casefold()
    if any(word in text for word in ("hoàn", "refund", "bao nhiêu", "amount")):
        return f"Số tiền hoàn đề xuất là {money.get('recommended_refund_brl', 0)} BRL."
    if any(word in text for word in ("trách", "responsible", "ai chịu", "party")):
        rendered = ", ".join(
            str(party.get("party_type"))
            + (f" ({party.get('party_id')})" if party.get("party_id") else "")
            for party in parties
        ) or "chưa xác định"
        return f"Bên chịu trách nhiệm: {rendered}."
    if any(word in text for word in ("bằng chứng", "evidence", "ref")):
        refs = output.get("evidence_refs") or []
        listed = ", ".join(str(ref) for ref in refs) if refs else "không có"
        return f"Bằng chứng đã trích: {listed}."
    return (
        f"Kết luận {assessment.get('primary_issue')} ({assessment.get('case_status')}), "
        f"hoàn {money.get('recommended_refund_brl', 0)} BRL."
    )


def message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for part in content or []:
        if isinstance(part, str):
            parts.append(part)
        else:
            parts.append(str(getattr(part, "text", "")))
    return " ".join(part for part in parts if part)


def _patch(op: Any) -> dict[str, Any]:
    if isinstance(op, dict):
        return op
    if hasattr(op, "model_dump"):
        return op.model_dump(mode="json")
    return {"op": op.op, "path": op.path, "value": getattr(op, "value", None)}


def apply_state(snapshot: dict[str, Any], deltas: list[Any]) -> dict[str, Any]:
    """Apply the few JSON Patch operations this server emits."""
    state = json.loads(json.dumps(snapshot))
    for ops in deltas:
        for raw in ops:
            op = _patch(raw)
            if op["op"] == "add" and op["path"] == "/timeline/-":
                state["timeline"].append(op["value"])
            elif op["op"] == "replace":
                state[op["path"].lstrip("/")] = op["value"]
            else:
                raise ValueError(f"unsupported patch: {op}")
    return state


class InvestigationSession:
    def __init__(self, root: Path, store: dict[str, dict[str, Any]] | None = None) -> None:
        self.root = root
        self.store = store if store is not None else {}
        self.contracts = Contracts(root / "contracts" / "schemas")

    def iter_run(
        self,
        payload: Any,
        *,
        gateway_factory: GatewayFactory | None = None,
        solver: Solver | None = None,
        trace_path: Path | None = None,
        policy: RetryPolicy | None = None,
    ) -> AsyncIterator[Any]:
        return self._iterate(payload, gateway_factory, solver or solve_case, trace_path, policy)

    async def _iterate(
        self,
        payload: Any,
        gateway_factory: GatewayFactory | None,
        solver: Solver,
        trace_path: Path | None,
        policy: RetryPolicy | None,
    ) -> AsyncIterator[Any]:
        queue: asyncio.Queue[Any] = asyncio.Queue()
        sentinel = object()

        async def produce() -> None:
            try:
                await self._produce(
                    payload, queue.put_nowait, gateway_factory, solver, trace_path, policy,
                )
            except Exception as exc:
                queue.put_nowait(RunErrorEvent(message=f"Investigation failed: {exc}"))
            queue.put_nowait(sentinel)

        task = asyncio.create_task(produce())
        stopped = False
        try:
            while True:
                item = await queue.get()
                if item is sentinel:
                    break
                if stopped:
                    continue
                yield item
                if _event_name(item) == "RUN_ERROR":
                    stopped = True
        finally:
            await task

    async def _produce(
        self,
        payload: Any,
        emit: Callable[[Any], None],
        gateway_factory: GatewayFactory | None,
        solver: Solver,
        trace_path: Path | None,
        policy: RetryPolicy | None,
    ) -> None:
        thread_id = payload.thread_id
        run_id = payload.run_id
        props = dict(payload.forwarded_props or {})
        action = str(props.get("action") or "")
        case_id = str(props.get("caseId") or props.get("case_id") or "")
        question = message_text(payload.messages[-1]) if payload.messages else ""
        if not action:
            action = "investigate" if CASE_ID_PATTERN.fullmatch(case_id or question) else "ask"
            if not case_id and CASE_ID_PATTERN.fullmatch(question):
                case_id = question
        emit(RunStartedEvent(thread_id=thread_id, run_id=run_id))
        if action == "ask":
            self._say(emit, run_id, answer_from_output(self.store.get(thread_id), question))
            emit(RunFinishedEvent(thread_id=thread_id, run_id=run_id))
            return
        if not CASE_ID_PATTERN.fullmatch(case_id):
            emit(RunErrorEvent(message=f"invalid case_id: {case_id!r}"))
            return
        emit(StateSnapshotEvent(snapshot={"status": "running", "timeline": [], "output": None}))
        path = trace_path or (self.root / "traces" / "agui-trace.jsonl")
        trace = ObservingTrace(TraceWriter(path, self.contracts), emit)
        case = self._case(case_id, props.get("case"))
        trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
        factory = gateway_factory or self._live_gateway
        try:
            async with factory() as raw:
                gateway = ResilientGateway(
                    ObservingSource(raw, emit),
                    policy or RetryPolicy(),
                )
                output = await solver(case, gateway, trace)
        except Exception as exc:
            emit(RunErrorEvent(message=f"Investigation failed: {exc}"))
            return
        trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
        self.store[thread_id] = output
        emit(StateDeltaEvent(delta=[
            {"op": "replace", "path": "/output", "value": output},
            {"op": "replace", "path": "/status", "value": "done"},
        ]))
        self._say(emit, run_id, answer_from_output(output, "kết luận"))
        emit(RunFinishedEvent(thread_id=thread_id, run_id=run_id))

    def _case(self, case_id: str, supplied: Any) -> dict[str, Any]:
        if isinstance(supplied, dict) and supplied.get("case_id") == case_id:
            return supplied
        path = (self.root / "inputs" / f"{case_id}.json").resolve()
        inputs = (self.root / "inputs").resolve()
        if path.parent != inputs or not path.is_file():
            raise ValueError(f"no input for {case_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _live_gateway(self) -> AbstractAsyncContextManager[Any]:
        from student_agent.config import Settings
        from student_agent.mcp_gateway import connect_gateway

        settings = Settings.load(self.root)
        return connect_gateway(settings.mcp_endpoint, settings.team_api_key, self.contracts)

    def _say(self, emit: Callable[[Any], None], run_id: str, text: str) -> None:
        message_id = f"msg-{run_id}"
        emit(TextMessageStartEvent(message_id=message_id, role="assistant"))
        emit(TextMessageContentEvent(message_id=message_id, delta=text))
        emit(TextMessageEndEvent(message_id=message_id))


def encode_sse(events: list[Any]) -> str:
    encoder = EventEncoder()
    return "".join(encoder.encode(event) for event in events)


def _event_name(event: Any) -> str:
    value = getattr(event, "type", "")
    return value.value if hasattr(value, "value") else str(value)


__all__ = [
    "REQUIRED_TRACE",
    "InvestigationSession",
    "answer_from_output",
    "apply_state",
    "encode_sse",
]
