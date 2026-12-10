"""AG-UI event order, JSON Patch state, follow-up answers, and solver failures."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from advanced.agui.runtime import (
    REQUIRED_TRACE,
    InvestigationSession,
    apply_state,
    encode_sse,
)
from ag_ui.core import RunAgentInput

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = {
    "evidence_ref": "ev_MOCK_abcdefghijklmnopqrst",
    "domain": "order",
    "data": {"found": True, "order_id": "order-1"},
}


class Scripted:
    def __init__(self, steps: list) -> None:
        self.steps = list(steps)

    async def list_tools(self) -> list[str]:
        return ["get_order"]

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict:
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def _factory(source: Scripted):
    @asynccontextmanager
    async def opened():
        yield source

    return opened


async def _solver(case, gateway, trace):
    case_id = case["case_id"]
    trace.emit(
        case_id=case_id, event_type="task_assigned", actor="coordinator",
        target="order-agent", decision_code="LOOKUP_ORDER",
    )
    evidence = await gateway.call("get_order", case_id=case_id, order_id="order-1")
    trace.emit(
        case_id=case_id, event_type="tool_result_consumed", actor="order-agent",
        tool_name="get_order", evidence_refs=[evidence["evidence_ref"]],
    )
    trace.emit(
        case_id=case_id, event_type="handoff", actor="order-agent",
        target="coordinator", decision_code="ORDER_FOUND",
    )
    trace.emit(
        case_id=case_id, event_type="verification_completed", actor="verifier",
        decision_code="PASS", evidence_refs=[evidence["evidence_ref"]],
    )
    return {
        "case_id": case_id,
        "assessment": {
            "primary_issue": "canceled_order_paid",
            "case_status": "action_required",
            "confidence": 0.9,
        },
        "root_cause_analysis": {
            "responsible_parties": [{"party_type": "platform", "party_id": None}],
        },
        "evidence_refs": [evidence["evidence_ref"]],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": 56.47,
            "refund_lines": [],
        },
    }


async def _broken(case, gateway, trace):
    raise NotImplementedError("Implement the L3A investigation")


def _payload(run_id: str, content: str, **props) -> RunAgentInput:
    return RunAgentInput.model_validate({
        "threadId": "thread-1",
        "runId": run_id,
        "messages": [{"id": run_id + "-user", "role": "user", "content": content}],
        "tools": [],
        "context": [],
        "forwardedProps": props,
    })


def _names(events) -> list[str]:
    names = []
    for event in events:
        value = event.type
        names.append(value.value if hasattr(value, "value") else str(value))
    return names


async def _collect(session, payload, source, solver, trace_path: Path):
    from student_agent.resilience import RetryPolicy

    events = []
    async for event in session.iter_run(
        payload,
        gateway_factory=_factory(source),
        solver=solver,
        trace_path=trace_path,
        policy=RetryPolicy(max_attempts=3, base_delay=0, max_delay=0, jitter=0, call_timeout=2),
    ):
        events.append(event)
    return events


def _assert_order(events) -> None:
    names = _names(events)
    assert names[0] == "RUN_STARTED"
    assert names[-1] in {"RUN_FINISHED", "RUN_ERROR"}
    if "RUN_ERROR" in names:
        assert names[-1] == "RUN_ERROR"
    text_open = None
    tools: dict[str, list[str]] = {}
    steps: list[str] = []
    for event, name in zip(events, names, strict=True):
        if name == "TEXT_MESSAGE_START":
            assert text_open is None
            text_open = event.message_id
        elif name == "TEXT_MESSAGE_CONTENT":
            assert event.message_id == text_open
        elif name == "TEXT_MESSAGE_END":
            assert event.message_id == text_open
            text_open = None
        elif name.startswith("TOOL_CALL_"):
            tools.setdefault(event.tool_call_id, []).append(name)
        elif name == "STEP_STARTED":
            steps.append(event.step_name)
        elif name == "STEP_FINISHED":
            assert steps.pop() == event.step_name
    assert text_open is None
    assert steps == []
    for sequence in tools.values():
        assert sequence == [
            "TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT",
        ]


def test_investigation_order_patch_and_follow_up(tmp_path: Path) -> None:
    session = InvestigationSession(REPO, {})
    case = {
        "case_id": "L3A_MOCK_001",
        "referenced_order_ids": ["order-1"],
        "customer_message": "charged",
    }

    async def scenario():
        source = Scripted([RuntimeError("503 service unavailable"), EVIDENCE])
        first = await _collect(
            session,
            _payload(
                "run-1", "L3A_MOCK_001", action="investigate", caseId="L3A_MOCK_001", case=case,
            ),
            source,
            _solver,
            tmp_path / "agui-trace.jsonl",
        )
        _assert_order(first)
        names = _names(first)
        assert names[-1] == "RUN_FINISHED"
        tool_ids = [
            event.tool_call_id
            for event, name in zip(first, names, strict=True)
            if name == "TOOL_CALL_START"
        ]
        assert len(tool_ids) == 2
        snapshot = next(event.snapshot for event in first if _names([event])[0] == "STATE_SNAPSHOT")
        deltas = [event.delta for event in first if _names([event])[0] == "STATE_DELTA"]
        state = apply_state(snapshot, deltas)
        assert state["status"] == "done"
        assert state["output"]["case_id"] == "L3A_MOCK_001"
        assert set(REQUIRED_TRACE) <= {item["event_type"] for item in state["timeline"]}
        assert "customer_message" not in json.dumps(encode_sse(first))
        wire = json.loads(encode_sse(first).split("\n\n")[0].removeprefix("data: "))
        assert wire["type"] == "RUN_STARTED"

        second = await _collect(
            session,
            _payload("run-2", "hoàn bao nhiêu?", action="ask"),
            Scripted([]),
            _solver,
            tmp_path / "agui-trace-2.jsonl",
        )
        _assert_order(second)
        answer = "".join(
            event.delta for event, name in zip(second, _names(second), strict=True)
            if name == "TEXT_MESSAGE_CONTENT"
        )
        assert "56.47" in answer
        assert (tmp_path / "agui-trace.jsonl").is_file()

    asyncio.run(scenario())


def test_solver_error_ends_the_stream(tmp_path: Path) -> None:
    session = InvestigationSession(REPO, {})
    case = {"case_id": "L3A_MOCK_001", "referenced_order_ids": ["order-1"]}

    async def scenario():
        events = await _collect(
            session,
            _payload(
                "run-err", "L3A_MOCK_001",
                action="investigate", caseId="L3A_MOCK_001", case=case,
            ),
            Scripted([]),
            _broken,
            tmp_path / "agui-trace.jsonl",
        )
        names = _names(events)
        assert names[0] == "RUN_STARTED"
        assert names[-1] == "RUN_ERROR"
        assert "RUN_FINISHED" not in names
        message = events[-1].message
        assert "Implement the L3A" in message

    asyncio.run(scenario())
