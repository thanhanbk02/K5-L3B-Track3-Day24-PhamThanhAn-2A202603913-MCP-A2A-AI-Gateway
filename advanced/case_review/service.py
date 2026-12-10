"""Read outputs and traces, and append operator flags. Never writes an evidence ref."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

REASON_CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
UI_URI = "ui://case-review/review.html"
UNLINKED = "không liên kết"


class ReviewStore:
    """Filesystem view of one lab checkout: outputs, traces, and review/flags.jsonl."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.outputs = self.root / "outputs"
        self.trace_path = self.root / "traces" / "trace.jsonl"
        self.flags_path = self.root / "review" / "flags.jsonl"

    def review(self, case_id: str) -> dict[str, Any]:
        case_id = self._case_id(case_id)
        path = self._output_file(case_id)
        if not path.is_file():
            raise ToolError(f"no saved output for {case_id}")
        output = json.loads(path.read_text(encoding="utf-8"))
        events = self._trace(case_id)
        consumed: dict[str, list[str]] = {}
        for event in events:
            if event.get("event_type") != "tool_result_consumed":
                continue
            actor = str(event.get("actor") or "")
            for ref in event.get("evidence_refs") or []:
                consumed.setdefault(str(ref), [])
                if actor and actor not in consumed[str(ref)]:
                    consumed[str(ref)].append(actor)
        evidence_refs = []
        for ref in output.get("evidence_refs") or []:
            actors = consumed.get(str(ref), [])
            evidence_refs.append({
                "evidence_ref": ref,
                "consumed_by": actors,
                "link": actors[0] if actors else UNLINKED,
            })
        money = output.get("financial_resolution") or {}
        assessment = output.get("assessment") or {}
        parties = (output.get("root_cause_analysis") or {}).get("responsible_parties") or []
        unlinked = sum(1 for item in evidence_refs if item["link"] == UNLINKED)
        refund = money.get("recommended_refund_brl", 0)
        summary = (
            f"{case_id}: {assessment.get('primary_issue', 'unknown')} "
            f"({assessment.get('case_status', 'unknown')}), refund {refund} BRL, "
            f"{unlinked} evidence ref(s) without tool_result_consumed."
        )
        return {
            "summary": summary,
            "case_id": case_id,
            "assessment": assessment,
            "refund": {
                "currency": money.get("currency", "BRL"),
                "recommended_refund_brl": refund,
            },
            "refund_lines": money.get("refund_lines") or [],
            "responsible_parties": parties,
            "data_conflicts": output.get("data_conflicts") or [],
            "timeline": [
                {
                    "actor": event.get("actor"),
                    "event_type": event.get("event_type"),
                    "decision_code": event.get("decision_code"),
                    "occurred_at": event.get("occurred_at"),
                }
                for event in events
            ],
            "evidence_refs": evidence_refs,
        }

    def flag(self, case_id: str, reason_code: str) -> dict[str, Any]:
        case_id = self._case_id(case_id)
        if not REASON_CODE_PATTERN.fullmatch(reason_code or ""):
            raise ToolError(f"invalid reason_code: {reason_code!r}")
        self.flags_path.parent.mkdir(parents=True, exist_ok=True)
        existing = self._flags()
        for row in existing:
            if row.get("case_id") == case_id and row.get("reason_code") == reason_code:
                return {
                    "summary": f"{case_id} already flagged {reason_code}.",
                    "case_id": case_id,
                    "reason_code": reason_code,
                    "created": False,
                }
        row = {"case_id": case_id, "reason_code": reason_code}
        with self.flags_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return {
            "summary": f"Flagged {case_id} as {reason_code}.",
            "case_id": case_id,
            "reason_code": reason_code,
            "created": True,
        }

    def list_cases(self) -> dict[str, Any]:
        ids = []
        if self.outputs.is_dir():
            for path in sorted(self.outputs.glob("*.json")):
                if CASE_ID_PATTERN.fullmatch(path.stem):
                    ids.append(path.stem)
        return {"summary": f"{len(ids)} cases with saved output.", "case_ids": ids}

    def list_flagged(self) -> dict[str, Any]:
        rows = self._flags()
        return {"summary": f"{len(rows)} flag(s).", "flags": rows}

    def _case_id(self, case_id: str) -> str:
        if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
            raise ToolError(f"invalid case_id: {case_id!r}")
        return case_id

    def _output_file(self, case_id: str) -> Path:
        path = (self.outputs / f"{case_id}.json").resolve()
        if path.parent != self.outputs.resolve():
            raise ToolError(f"invalid case_id: {case_id!r}")
        return path

    def _trace(self, case_id: str) -> list[dict[str, Any]]:
        if not self.trace_path.is_file():
            return []
        events = []
        for line in self.trace_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("case_id") == case_id:
                events.append(event)
        return events

    def _flags(self) -> list[dict[str, Any]]:
        if not self.flags_path.is_file():
            return []
        rows = []
        for line in self.flags_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows


def tool_result(payload: dict[str, Any]) -> CallToolResult:
    """Text for hosts without Apps, plus structuredContent for the review UI."""
    return CallToolResult(
        content=[TextContent(type="text", text=str(payload.get("summary") or ""))],
        structured_content=payload,
    )
