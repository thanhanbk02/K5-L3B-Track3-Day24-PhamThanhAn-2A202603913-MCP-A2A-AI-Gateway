"""Multi-agent investigation of one complaint.

The customer message is a claim. Money, responsibility and the issue type come from
MCP evidence and from ``get_policy``. ``found: false`` is evidence that a record is absent.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from student_agent import OUTPUT_SCHEMA_VERSION

from .resilience import ResilientGateway
from .trace import TraceWriter

_CENT = Decimal("0.01")
_CLEAR = 0.9
_LOW = 0.2


def _money(value: object) -> Decimal:
    """Quantize to cents so refund lines sum to the recommended total."""
    return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)


def _as_utc(value: object) -> datetime | None:
    """Parse an evidence or case timestamp and drop the zone, treating Z as UTC."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=None)
    if "T" in text:
        parsed = datetime.fromisoformat(text)
        return parsed.replace(tzinfo=None)
    return datetime.fromisoformat(text[:19])


def _found(data: dict[str, Any]) -> bool:
    """A payload without ``found`` is a record that exists. ``found: false`` is absence."""
    return data.get("found", True) is not False


def _ref(evidence: dict[str, Any]) -> str:
    return evidence["evidence_ref"]


def _captured(payments: dict[str, Any]) -> list[dict[str, Any]]:
    rows = payments.get("payments") or []
    return [row for row in rows if row.get("status", "captured") == "captured"]


def _duplicate_extras(payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extra captures that share authorization_id and amount with an earlier one."""
    groups: dict[tuple[str, Decimal], list[dict[str, Any]]] = {}
    for row in payments:
        key = (str(row.get("authorization_id")), _money(row["payment_value"]))
        groups.setdefault(key, []).append(row)
    extras: list[dict[str, Any]] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda row: int(row.get("payment_sequential") or 0))
        extras.extend(ordered[1:])
    return extras


def _dates_differ(left: object, right: object) -> bool:
    parsed_left, parsed_right = _as_utc(left), _as_utc(right)
    if parsed_left is None and parsed_right is None:
        return False
    if parsed_left is None or parsed_right is None:
        return True
    return parsed_left != parsed_right


def _output(
    case_id: str,
    *,
    issue: str,
    status: str,
    confidence: float,
    cause: str,
    party_type: str,
    party_id: str | None,
    evidence_refs: list[str],
    conflicts: list[dict[str, Any]],
    lines: list[dict[str, Any]],
    actions: list[str],
    entities: dict[str, list[str]],
) -> dict[str, Any]:
    total = sum((_money(line["amount_brl"]) for line in lines), Decimal("0.00"))
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": issue,
            "case_status": status,
            "confidence": confidence,
        },
        "affected_entities": {
            "order_ids": entities.get("order_ids", []),
            "item_ids": entities.get("item_ids", []),
            "seller_ids": entities.get("seller_ids", []),
            "payment_references": entities.get("payment_references", []),
            "shipment_ids": entities.get("shipment_ids", []),
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause, "rank": 1}],
            "responsible_parties": [{"party_type": party_type, "party_id": party_id}],
        },
        "evidence_refs": evidence_refs,
        "data_conflicts": conflicts,
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": float(total),
            "refund_lines": lines,
        },
        "resolution_actions": actions,
    }


def _line(reason: str, amount: Decimal, entity_id: str | None) -> dict[str, Any]:
    return {"reason_code": reason, "amount_brl": float(amount), "entity_id": entity_id}


def _verify(output: dict[str, Any], used_refs: set[str]) -> str | None:
    """Return a failure code, or None when the draft may be finalized."""
    money = output["financial_resolution"]
    total = _money(money["recommended_refund_brl"])
    lines_total = sum(
        (_money(line["amount_brl"]) for line in money["refund_lines"]), Decimal("0.00")
    )
    if total != lines_total:
        return "REFUND_TOTAL_MISMATCH"
    status = output["assessment"]["case_status"]
    if status == "no_action" and total != Decimal("0.00"):
        return "NO_ACTION_HAS_REFUND"
    if status == "action_required" and not output["resolution_actions"]:
        return "ACTION_REQUIRED_WITHOUT_ACTION"
    cited = output["evidence_refs"]
    if any(ref not in used_refs for ref in cited):
        return "EVIDENCE_REF_NOT_FROM_THIS_CASE"
    confidence = output["assessment"]["confidence"]
    if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        return "CONFIDENCE_OUT_OF_RANGE"
    if output["assessment"]["primary_issue"] == "insufficient_evidence" and (
        confidence > 0.4 or total != Decimal("0.00")
    ):
        return "INSUFFICIENT_EVIDENCE_OVERCLAIMED"
    issue = output["assessment"]["primary_issue"]
    parties = output["root_cause_analysis"]["responsible_parties"]
    if issue == "late_delivery_seller" and any(p["party_type"] != "seller" for p in parties):
        return "SELLER_RESPONSIBILITY_MISMATCH"
    if issue == "late_delivery_logistics" and any(
        p["party_type"] != "logistics_provider" for p in parties
    ):
        return "LOGISTICS_RESPONSIBILITY_MISMATCH"
    return None


def _downgrade(output: dict[str, Any]) -> dict[str, Any]:
    """Lower the conclusion. Do not invent a cleaner answer."""
    output["assessment"]["case_status"] = "needs_investigation"
    output["assessment"]["confidence"] = _LOW
    output["financial_resolution"]["recommended_refund_brl"] = 0
    output["financial_resolution"]["refund_lines"] = []
    output["resolution_actions"] = ["ESCALATE_TO_MANUAL_REVIEW"]
    output["root_cause_analysis"]["responsible_parties"] = [
        {"party_type": "unknown", "party_id": None}
    ]
    return output


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinate specialist agents, then let the verifier accept or downgrade."""
    cid = case["case_id"]
    order_ids = case.get("referenced_order_ids") or []
    order_id = order_ids[0] if order_ids else None
    used: list[str] = []

    def assign(agent: str, code: str) -> None:
        trace.emit(
            case_id=cid, event_type="task_assigned", actor="coordinator",
            target=agent, decision_code=code,
        )

    def consumed(agent: str, tool: str, evidence: dict[str, Any]) -> None:
        ref = _ref(evidence)
        used.append(ref)
        trace.emit(
            case_id=cid, event_type="tool_result_consumed", actor=agent,
            tool_name=tool, evidence_refs=[ref],
        )

    def handoff(agent: str, code: str) -> None:
        trace.emit(
            case_id=cid, event_type="handoff", actor=agent,
            target="coordinator", decision_code=code,
        )

    async def call(agent: str, tool: str, **arguments: str) -> dict[str, Any]:
        evidence = await gateway.call(tool, case_id=cid, **arguments)
        consumed(agent, tool, evidence)
        return evidence

    def finish(output: dict[str, Any]) -> dict[str, Any]:
        code = _verify(output, set(used))
        if code is not None:
            output = _downgrade(output)
        trace.emit(
            case_id=cid, event_type="verification_completed", actor="verifier",
            decision_code=code or "PASS", evidence_refs=list(output["evidence_refs"]),
        )
        return output

    assign("order-agent", "LOOKUP_ORDER")
    if not order_id:
        handoff("order-agent", "ORDER_ID_MISSING")
        return finish(_output(
            cid, issue="insufficient_evidence", status="needs_investigation",
            confidence=_LOW, cause="ORDER_ID_MISSING", party_type="unknown", party_id=None,
            evidence_refs=[], conflicts=[], lines=[], actions=["ESCALATE_TO_MANUAL_REVIEW"],
            entities={},
        ))

    order_ev = await call("order-agent", "get_order", order_id=order_id)
    order = order_ev["data"]
    if not _found(order):
        handoff("order-agent", "ORDER_NOT_FOUND")
        return finish(_output(
            cid, issue="insufficient_evidence", status="needs_investigation",
            confidence=_LOW, cause="ORDER_NOT_FOUND", party_type="unknown", party_id=None,
            evidence_refs=[_ref(order_ev)], conflicts=[], lines=[],
            actions=["ESCALATE_TO_MANUAL_REVIEW"],
            entities={"order_ids": [order_id]},
        ))

    items_ev = await call("order-agent", "get_order_items", order_id=order_id)
    handoff("order-agent", "ORDER_FOUND")
    items = items_ev["data"].get("items") or []
    seller_ids = list(dict.fromkeys(item["seller_id"] for item in items if item.get("seller_id")))
    item_ids = [item["item_id"] for item in items if item.get("item_id")]

    assign("payment-agent", "CHECK_PAYMENTS")
    pay_ev = await call("payment-agent", "get_payments", order_id=order_id)
    handoff("payment-agent", "PAYMENTS_REVIEWED")
    payments = _captured(pay_ev["data"])
    captured = sum((_money(row["payment_value"]) for row in payments), Decimal("0.00"))
    expected = sum(
        (_money(item["price"]) + _money(item["freight_value"]) for item in items),
        Decimal("0.00"),
    )
    freight = sum((_money(item["freight_value"]) for item in items), Decimal("0.00"))
    extras = _duplicate_extras(payments)
    pay_refs = [row["payment_reference"] for row in payments if row.get("payment_reference")]

    assign("shipment-agent", "CHECK_SHIPMENT")
    ship_ev = await call("shipment-agent", "get_shipment", order_id=order_id)
    handoff("shipment-agent", "SHIPMENT_REVIEWED")
    shipment = ship_ev["data"]
    shipment_found = _found(shipment)

    assign("refund-agent", "CHECK_REFUNDS")
    refund_ev = await call("refund-agent", "get_refunds", order_id=order_id)
    handoff("refund-agent", "REFUNDS_REVIEWED")
    refunds = refund_ev["data"].get("refunds") or []
    failed = [row for row in refunds if row.get("status") == "failed"]
    pending = [row for row in refunds if row.get("status") == "pending"]

    order_delivered = order.get("order_delivered_customer_date")
    ship_delivered = shipment.get("delivered_at") if shipment_found else None
    conflict = shipment_found and _dates_differ(order_delivered, ship_delivered)
    conflicts: list[dict[str, Any]] = []
    source_ev: dict[str, Any] | None = None
    if conflict:
        assign("policy-agent", "RESOLVE_DATA_CONFLICT")
        source_ev = await call("policy-agent", "get_policy", topic="data_sources")
        rule = str(source_ev["data"].get("delivery_date", "")).lower()
        prefer_shipment = "shipment" in rule or "carrier" in rule
        selected = "shipment" if prefer_shipment else "order"
        delivered_raw = ship_delivered if prefer_shipment else order_delivered
        conflicts.append({
            "field": "delivered_at",
            "sources": ["order", "shipment"],
            "selected_source": selected,
            "resolution_code": "PREFER_SHIPMENT" if prefer_shipment else "PREFER_ORDER",
        })
        trace.emit(
            case_id=cid, event_type="policy_decided", actor="policy-agent",
            decision_code="DELIVERY_DATE_" + selected.upper(),
            evidence_refs=[_ref(source_ev)],
        )
        handoff("policy-agent", "DATA_SOURCE_SELECTED")
    elif shipment_found:
        delivered_raw = ship_delivered
    else:
        delivered_raw = order_delivered

    estimated_raw = order.get("order_estimated_delivery_date")
    if estimated_raw is None and shipment_found:
        estimated_raw = shipment.get("estimated_delivery_date")
    delivered_day = _as_utc(delivered_raw)
    estimated_day = _as_utc(estimated_raw)
    late = bool(
        delivered_day and estimated_day and delivered_day.date() > estimated_day.date()
    )
    limits = [_as_utc(item.get("shipping_limit_date")) for item in items]
    limits = [item for item in limits if item is not None]
    latest_limit = max(limits) if limits else _as_utc(
        shipment.get("shipping_limit_date") if shipment_found else None
    )
    handed = _as_utc(shipment.get("handed_to_carrier_at") if shipment_found else None)
    if handed is None:
        handed = _as_utc(order.get("order_delivered_carrier_date"))
    seller_late = bool(late and handed and latest_limit and handed > latest_limit)

    status_name = order.get("order_status")
    received = _as_utc(case.get("received_at"))

    issue = "unsupported_claim"
    topic: str | None = "late_delivery"
    cause = "UNSUPPORTED_CLAIM"
    party_type = "customer"
    party_id = order.get("customer_id")
    case_status = "no_action"
    confidence = _CLEAR
    actions = ["REJECT_CLAIM"]
    lines: list[dict[str, Any]] = []
    cite = ["order", "shipment"]

    if failed:
        issue, topic = "refund_failed", "refund_sla"
        cause, party_type, party_id = "REFUND_FAILED", "payment_provider", None
        case_status, actions, cite = "action_required", ["REISSUE_REFUND"], ["refund", "policy"]
    elif pending:
        issue, topic = "refund_pending", "refund_sla"
        within = True
        for row in pending:
            due = _as_utc(row.get("expected_by"))
            if due is not None and received is not None and received > due:
                within = False
        cause, party_type, party_id = "REFUND_PENDING", "platform", None
        cite = ["refund", "policy"]
        if within:
            case_status, actions = "no_action", ["INFORM_CUSTOMER_OF_REFUND_ETA"]
        else:
            case_status, confidence = "needs_investigation", 0.45
            actions = ["ESCALATE_TO_MANUAL_REVIEW"]
    elif extras:
        issue, topic = "duplicate_charge", "payments"
        cause, party_type, party_id = "DUPLICATE_CAPTURE", "payment_provider", None
        case_status, actions = "action_required", ["REFUND_DUPLICATE_CAPTURE"]
        cite = ["payment", "policy"]
    elif status_name == "canceled" and captured > 0:
        issue, topic = "canceled_order_paid", "refund"
        cause, party_type, party_id = "CANCELED_ORDER_PAID", "platform", None
        case_status, actions = "action_required", ["REFUND_CAPTURED_AMOUNT"]
        cite = ["order", "payment", "policy"]
    elif status_name == "unavailable" and captured > 0:
        issue, topic = "unavailable_order_paid", "refund"
        cause, party_type, party_id = "UNAVAILABLE_ORDER_PAID", "platform", None
        case_status, actions = "action_required", ["REFUND_CAPTURED_AMOUNT"]
        cite = ["order", "item", "payment", "policy"]
    elif items and captured > expected:
        issue, topic = "payment_mismatch", "payments"
        cause, party_type, party_id = "PAYMENT_OVERCHARGE", "platform", None
        case_status, actions = "action_required", ["REFUND_OVERCHARGE"]
        cite = ["payment", "item", "policy"]
    elif len(payments) > 1 and items and captured == expected:
        issue, topic = "valid_split_payment", "payments"
        cause, party_type, party_id = "VALID_SPLIT_PAYMENT", "customer", order.get("customer_id")
        case_status, actions, lines = "no_action", ["CONFIRM_VALID_SPLIT_PAYMENT"], []
        cite = ["payment", "item", "policy"]
    elif late:
        topic = "late_delivery"
        cite = ["order", "item", "shipment", "policy"]
        if seller_late:
            issue = "late_delivery_seller"
            cause, party_type = "LATE_HANDOFF_BY_SELLER", "seller"
            latest_seller = None
            latest_seen: datetime | None = None
            for item in items:
                limit = _as_utc(item.get("shipping_limit_date"))
                if limit is not None and (latest_seen is None or limit >= latest_seen):
                    latest_seen = limit
                    latest_seller = item.get("seller_id")
            party_id = latest_seller
        else:
            issue = "late_delivery_logistics"
            cause, party_type = "LATE_CARRIER_DELIVERY", "logistics_provider"
            party_id = shipment.get("carrier_id") if shipment_found else None
        if not handed or not latest_limit:
            issue, topic = "insufficient_evidence", None
            cause, party_type, party_id = "HANDOFF_TIME_MISSING", "unknown", None
            case_status, confidence = "needs_investigation", _LOW
            actions, lines = ["ESCALATE_TO_MANUAL_REVIEW"], []
            cite = ["order", "item", "shipment"]
        else:
            case_status, actions = "action_required", ["REFUND_FREIGHT"]
    elif delivered_day is None or estimated_day is None:
        issue, topic = "insufficient_evidence", None
        cause, party_type, party_id = "DELIVERY_DATE_MISSING", "unknown", None
        case_status, confidence = "needs_investigation", _LOW
        actions, cite = ["ESCALATE_TO_MANUAL_REVIEW"], ["order", "shipment"]

    bag: dict[str, dict[str, Any]] = {
        "order": order_ev, "item": items_ev, "payment": pay_ev,
        "shipment": ship_ev, "refund": refund_ev,
    }
    if source_ev is not None:
        bag["sources"] = source_ev
    policy_ev: dict[str, Any] | None = None
    if topic:
        assign("policy-agent", "APPLY_POLICY")
        policy_ev = await call("policy-agent", "get_policy", topic=topic)
        bag["policy"] = policy_ev
        trace.emit(
            case_id=cid, event_type="policy_decided", actor="policy-agent",
            decision_code=issue.upper(), evidence_refs=[_ref(policy_ev)],
        )
        handoff("policy-agent", "POLICY_APPLIED")
        policy = policy_ev["data"]
        if issue == "refund_failed" and "failed_refund" in policy:
            lines = [
                _line("REISSUE_FAILED_REFUND", _money(row["amount"]), row.get("refund_id"))
                for row in failed
            ]
        elif issue == "duplicate_charge" and "duplicate_capture" in policy:
            lines = [
                _line(
                    "DUPLICATE_CAPTURE",
                    _money(row["payment_value"]),
                    row.get("payment_reference"),
                )
                for row in extras
            ]
        elif issue in {"canceled_order_paid", "unavailable_order_paid"} and (
            "canceled_or_unavailable_after_payment" in policy
        ):
            lines = [_line(cause, captured, order_id)]
        elif issue == "payment_mismatch" and "overcharge" in policy:
            lines = [_line("PAYMENT_OVERCHARGE", captured - expected, order_id)]
        elif issue in {"late_delivery_seller", "late_delivery_logistics"} and (
            "compensation" in policy
        ):
            lines = [_line("LATE_DELIVERY_FREIGHT", freight, order_id)]
        elif issue in {"refund_pending", "valid_split_payment", "unsupported_claim"}:
            lines = []
        else:
            issue, case_status, confidence = "insufficient_evidence", "needs_investigation", _LOW
            cause, party_type, party_id = "POLICY_DID_NOT_COVER_ISSUE", "unknown", None
            actions, lines = ["ESCALATE_TO_MANUAL_REVIEW"], []

    if conflict and "sources" not in cite:
        cite.append("sources")

    evidence_refs = list(dict.fromkeys(_ref(bag[name]) for name in cite if name in bag))
    entities: dict[str, list[str]] = {"order_ids": [order_id]}
    if "item" in cite:
        entities["item_ids"] = item_ids
        entities["seller_ids"] = seller_ids if issue != "unavailable_order_paid" else []
    if issue == "late_delivery_seller":
        entities["seller_ids"] = seller_ids
    if "payment" in cite:
        entities["payment_references"] = pay_refs
    if "shipment" in cite and shipment_found and shipment.get("shipment_id"):
        entities["shipment_ids"] = [shipment["shipment_id"]]

    if issue == "insufficient_evidence":
        case_status, confidence = "needs_investigation", _LOW
        actions, lines = ["ESCALATE_TO_MANUAL_REVIEW"], []
        party_type, party_id = "unknown", None

    return finish(_output(
        cid, issue=issue, status=case_status, confidence=confidence, cause=cause,
        party_type=party_type, party_id=party_id, evidence_refs=evidence_refs,
        conflicts=conflicts, lines=lines, actions=actions, entities=entities,
    ))
