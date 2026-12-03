"""AI assessment v2 guardrails (BR-18) and the claim timeline (BR-19)."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from tests.conftest import upload
from tests.integration.test_assessment_api import (
    BILL,
    assess,
    azure,
    latest,
    model_reply,
    ready_health_claim,
    review,
)


async def timeline(ctx: Any, claim_id: str, headers: Any) -> list[dict[str, Any]]:
    resp = await ctx.client.get(f"/claims/{claim_id}/timeline", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


# ------------------------------------------------------------------------------------------- v2 guardrails
async def test_invented_sources_are_removed_and_flagged(ctx: Any) -> None:
    azure(ctx, [model_reply(findings=[
        {"stance": "SUPPORTS", "text": "Bill total matches", "sources": ["DOC-1", "DOC-9", "INTERNET"]},
        {"stance": "SUPPORTS", "text": "Wording covers dengue", "sources": ["WORDING-1", "WORDING-7"]},
    ])])
    claim = await ready_health_claim(ctx)
    await assess(ctx, claim["id"])
    a = await latest(ctx, claim["id"])
    assert [f["sources"] for f in a["findings"]] == [["DOC-1"], ["WORDING-1"]]
    assert any(f["severity"] == "LOW" and "do not exist" in f["text"] for f in a["redFlags"])
    events = (await ctx.client.get("/claims/guardrail-events?kind=OUTPUT_INVALID", headers=ctx.admin)).json()["items"]
    assert sorted(events[0]["detail"]["droppedSources"]) == ["DOC-9", "INTERNET", "WORDING-7"]


async def test_unsourced_findings_lower_confidence(ctx: Any) -> None:
    azure(ctx, [model_reply(findings=[{"stance": "SUPPORTS", "text": "Looks fine", "sources": []}])])
    claim = await ready_health_claim(ctx)
    await assess(ctx, claim["id"])
    assert (await latest(ctx, claim["id"]))["confidenceBand"] == "LOW"


async def test_rejection_based_only_on_history_is_downgraded(ctx: Any) -> None:
    azure(ctx, [model_reply(recommendation="REJECT", suggestedAmount=None, findings=[
        {"stance": "CONCERN", "text": "Customer claimed twice before", "sources": ["HISTORY"]},
        {"stance": "SUPPORTS", "text": "Bills are consistent", "sources": ["DOC-1"]},
    ])])
    claim = await ready_health_claim(ctx)
    await assess(ctx, claim["id"])
    a = await latest(ctx, claim["id"])
    assert a["recommendation"] == "NEEDS_MORE_INFO"
    assert any(f["severity"] == "HIGH" and "claim history" in f["text"] for f in a["redFlags"])


async def test_rejection_with_document_grounds_stays(ctx: Any) -> None:
    azure(ctx, [model_reply(recommendation="REJECT", suggestedAmount=None, findings=[
        {"stance": "CONCERN", "text": "Bill dated before admission", "sources": ["DOC-1", "HISTORY"]},
    ])])
    claim = await ready_health_claim(ctx)
    await assess(ctx, claim["id"])
    assert (await latest(ctx, claim["id"]))["recommendation"] == "REJECT"


async def test_insufficient_evidence_accept_requests_information(ctx: Any) -> None:
    azure(ctx, [model_reply(recommendation="INSUFFICIENT_EVIDENCE", confidence="MEDIUM", suggestedAmount=5,
                            missingInformation=["Itemised hospital bill"])])
    claim = await ready_health_claim(ctx)
    await assess(ctx, claim["id"])
    a = await latest(ctx, claim["id"])
    assert a["recommendation"] == "INSUFFICIENT_EVIDENCE" and a["suggestedAmount"] is None
    resp = await review(ctx, claim["id"], a["id"], decision="ACCEPT")
    assert resp.status_code == 200 and resp.json()["claim"]["status"] == "UNDER_REVIEW"
    customer_view = (await ctx.client.get(f"/claims/{claim['id']}", headers=ctx.customer)).json()
    assert customer_view["requestedInformation"] == ["Itemised hospital bill"]
    items = await timeline(ctx, claim["id"], ctx.customer)
    assert items[-1]["kind"] == "INFO_REQUESTED" and items[-1]["note"] == "Itemised hospital bill"


async def test_v1_rows_still_render(ctx: Any) -> None:
    claim = await ready_health_claim(ctx)
    async with ctx.engine.begin() as conn:
        await conn.execute(text(
            "INSERT INTO claim_assessments (id, claim_id, status, recommendation, confidence, details, document_ids,"
            " requested_by, created_at, completed_at) VALUES (:id, :c, 'COMPLETED', 'APPROVE', 84, :d, '[]', :c,"
            " :now, :now)"
        ), {"id": uuid.uuid4(), "c": uuid.UUID(claim["id"]), "now": datetime.now(UTC),
            "d": '{"reasons": ["Amounts match"], "redFlags": ["Sunday bill"], "ruleChecks": []}'})
    a = await latest(ctx, claim["id"])
    assert a["confidenceBand"] == "HIGH" and a["confidence"] == 84
    assert a["findings"] == [{"stance": "SUPPORTS", "text": "Amounts match", "sources": []}]
    assert a["redFlags"] == [{"severity": "MEDIUM", "text": "Sunday bill"}]


# ------------------------------------------------------------------------------------------- timeline (BR-19)
async def test_timeline_records_the_claim_journey(ctx: Any) -> None:
    claim = await ready_health_claim(ctx)
    await assess(ctx, claim["id"])
    a = await latest(ctx, claim["id"])
    await review(ctx, claim["id"], a["id"], decision="ACCEPT", note="Bills verified, approved in full")
    kinds = [(e["kind"], e["status"]) for e in await timeline(ctx, claim["id"], ctx.customer)]
    assert kinds == [("FILED", "SUBMITTED"), ("DOCUMENT_ADDED", None), ("DOCUMENT_ADDED", None),
                     ("DOCUMENT_ADDED", None), ("REVIEW_STARTED", "UNDER_REVIEW"), ("STATUS_CHANGED", "APPROVED")]
    last = (await timeline(ctx, claim["id"], ctx.customer))[-1]
    assert last["note"] == "Bills verified, approved in full" and "actorId" not in last


async def test_notes_internal_and_customer_visible(ctx: Any) -> None:
    claim = await ready_health_claim(ctx, full=False)
    url = f"/claims/{claim['id']}/notes"
    assert (await ctx.client.post(url, json={"note": "hi"}, headers=ctx.customer)).status_code == 403
    shown = await ctx.client.post(url, json={"note": "We called the hospital to confirm the bill."}, headers=ctx.admin)
    assert shown.status_code == 201 and shown.json()["visibleToCustomer"] is True
    hidden = await ctx.client.post(url, json={"note": "Possible duplicate, check", "visibleToCustomer": False},
                                   headers=ctx.admin)
    assert hidden.status_code == 201
    customer_notes = [e["note"] for e in await timeline(ctx, claim["id"], ctx.customer) if e["kind"] == "NOTE"]
    staff_notes = [e["note"] for e in await timeline(ctx, claim["id"], ctx.admin) if e["kind"] == "NOTE"]
    assert customer_notes == ["We called the hospital to confirm the bill."]
    assert staff_notes == ["We called the hospital to confirm the bill.", "Possible duplicate, check"]
    assert (await ctx.client.get(f"/claims/{claim['id']}/timeline", headers=ctx.other)).status_code == 403


async def test_manual_status_change_is_on_the_timeline(ctx: Any) -> None:
    claim = await ready_health_claim(ctx, full=False)
    await ctx.client.patch(f"/claims/{claim['id']}/status", json={"status": "REJECTED", "reason": "Not covered"},
                           headers=ctx.admin)
    last = (await timeline(ctx, claim["id"], ctx.customer))[-1]
    assert (last["kind"], last["status"], last["note"]) == ("STATUS_CHANGED", "REJECTED", "Not covered")


async def test_old_claims_get_a_filed_entry(ctx: Any) -> None:
    claim = await ready_health_claim(ctx, full=False)
    async with ctx.engine.begin() as conn:
        await conn.execute(text("DELETE FROM claim_events"))
    items = await timeline(ctx, claim["id"], ctx.customer)
    assert [i["kind"] for i in items] == ["FILED"] and items[0]["id"] is None
    assert (await upload(ctx, claim["id"], BILL, "ID_PROOF")).status_code == 201


async def test_amount_is_computed_from_grounded_bill_lines(ctx: Any) -> None:
    # BILL text says "Total INR 40,000"; the second line's figure is printed nowhere (hallucinated)
    azure(ctx, [model_reply(suggestedAmount=9_000_000, amountBreakdown=[
        {"item": "Hospital bill total", "billed": 4_000_000, "admissible": 3_600_000,
         "reason": "Consumables are not payable", "sources": ["DOC-1", "WORDING-1"]},
        {"item": "Surgery", "billed": 5_000_000, "admissible": 5_000_000, "reason": "Covered", "sources": ["DOC-1"]},
    ])])
    claim = await ready_health_claim(ctx, amount=4_000_000)
    await assess(ctx, claim["id"])
    a = await latest(ctx, claim["id"])
    assert [b["verified"] for b in a["amountBreakdown"]] == [True, False]
    assert a["computedPayable"] == 3_600_000 and a["suggestedAmount"] == 3_600_000
    assert any(f["severity"] == "HIGH" and "not printed" in f["text"] for f in a["redFlags"])
