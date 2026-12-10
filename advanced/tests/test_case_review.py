"""In-process MCP client checks for the case-review Apps server."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from advanced.case_review.server import build_server
from mcp import Client

REF_LINKED = "ev_MOCK_linked_ref_value_0001"
REF_ORPHAN = "ev_MOCK_orphan_ref_value_0001"


def _write_case(root: Path) -> None:
    output = {
        "case_id": "L3A_MOCK_001",
        "assessment": {
            "primary_issue": "canceled_order_paid",
            "case_status": "action_required",
            "confidence": 0.9,
        },
        "root_cause_analysis": {
            "responsible_parties": [{"party_type": "platform", "party_id": None}],
        },
        "evidence_refs": [REF_LINKED, REF_ORPHAN],
        "data_conflicts": [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": 56.47,
            "refund_lines": [{
                "reason_code": "CANCELED_ORDER_PAID",
                "amount_brl": 56.47,
                "entity_id": "order-1",
            }],
        },
    }
    (root / "outputs").mkdir()
    (root / "outputs" / "L3A_MOCK_001.json").write_text(json.dumps(output), encoding="utf-8")
    (root / "outputs" / "L3A_MOCK_002.json").write_text("{}", encoding="utf-8")
    event = {
        "case_id": "L3A_MOCK_001",
        "event_type": "tool_result_consumed",
        "actor": "payment-agent",
        "tool_name": "get_payments",
        "evidence_refs": [REF_LINKED],
        "occurred_at": "2026-12-10T16:24:34Z",
    }
    trace = root / "traces"
    trace.mkdir()
    (trace / "trace.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")


def test_review_app_contract(tmp_path: Path) -> None:
    _write_case(tmp_path)

    async def scenario() -> None:
        async with Client(build_server(tmp_path)) as client:
            listed = await client.list_tools()
            by_name = {tool.name: tool for tool in listed.tools}
            review_meta = _meta(by_name["review_case"])
            assert review_meta["ui"]["resourceUri"] == "ui://case-review/review.html"
            flag_meta = _meta(by_name["flag_case"])
            assert flag_meta["ui"]["visibility"] == ["app"]
            assert "list_cases" in by_name and "list_flagged" in by_name

            resource = await client.read_resource("ui://case-review/review.html")
            block = resource.contents[0]
            mime = getattr(block, "mime_type", None) or getattr(block, "mimeType", None)
            assert mime == "text/html;profile=mcp-app"
            html = block.text or ""
            assert "innerHTML" not in html
            assert "postMessage" in html

            reviewed = await client.call_tool("review_case", {"case_id": "L3A_MOCK_001"})
            data = _structured(reviewed)
            links = {item["evidence_ref"]: item["link"] for item in data["evidence_refs"]}
            assert links[REF_LINKED] == "payment-agent"
            assert links[REF_ORPHAN] == "không liên kết"
            assert reviewed.content[0].text

            rejected = await client.call_tool("review_case", {"case_id": "../secrets"})
            assert getattr(rejected, "is_error", None) or getattr(rejected, "isError", None)
            assert "invalid case_id" in rejected.content[0].text

            first = await client.call_tool(
                "flag_case", {"case_id": "L3A_MOCK_001", "reason_code": "NEEDS_MANUAL_REVIEW"},
            )
            second = await client.call_tool(
                "flag_case", {"case_id": "L3A_MOCK_001", "reason_code": "NEEDS_MANUAL_REVIEW"},
            )
            assert _structured(first)["created"] is True
            assert _structured(second)["created"] is False
            lines = (tmp_path / "review" / "flags.jsonl").read_text(encoding="utf-8").splitlines()
            assert len(lines) == 1
            flagged = await client.call_tool("list_flagged", {})
            assert _structured(flagged)["flags"] == [{
                "case_id": "L3A_MOCK_001",
                "reason_code": "NEEDS_MANUAL_REVIEW",
            }]

    asyncio.run(scenario())


def _structured(result) -> dict:
    data = getattr(result, "structured_content", None)
    if data is None:
        data = getattr(result, "structuredContent", None)
    return data or {}


def _meta(tool) -> dict:
    raw = tool.meta
    if raw is None:
        return {}
    if hasattr(raw, "model_dump"):
        return raw.model_dump()
    return dict(raw)
