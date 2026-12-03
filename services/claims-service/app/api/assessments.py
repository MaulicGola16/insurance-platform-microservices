"""AI pre-assessment endpoints with a human in the loop (ADR-0007, BR-12..BR-15)."""

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from app.api.claims import (
    CLAIM_NOT_FOUND,
    FORBIDDEN,
    INFO_RECOMMENDATIONS,
    Db,
    User,
    add_event,
    apply_transition,
    bearer,
    can_view,
    claim_view,
    documents_by_claim,
)
from app.models.claim import ClaimAssessmentRow, ClaimDocumentRow, ClaimRow
from app.schemas.claim import AssessmentReviewRequest
from app.services.assessment import effective_status

router = APIRouter(tags=["assessments"])


def is_stale(row: ClaimAssessmentRow, current_doc_ids: set[str]) -> bool:
    return set(row.document_ids or []) != current_doc_ids


def band_of(row: ClaimAssessmentRow) -> str | None:
    """v2 rows store a band; v1 rows a 0-100 number, mapped for display."""
    if row.confidence_band:
        return row.confidence_band
    if row.confidence is None:
        return None
    return "HIGH" if row.confidence >= 80 else "MEDIUM" if row.confidence >= 55 else "LOW"


def findings_of(details: dict[str, Any]) -> list[dict[str, Any]]:
    if "findings" in details:
        return list(details["findings"])
    return [{"stance": "SUPPORTS", "text": r, "sources": []} for r in details.get("reasons", [])]  # v1


def red_flags_of(details: dict[str, Any]) -> list[dict[str, str]]:
    return [f if isinstance(f, dict) else {"severity": "MEDIUM", "text": str(f)} for f in details.get("redFlags", [])]


def assessment_view(row: ClaimAssessmentRow, current_doc_ids: set[str]) -> dict[str, Any]:
    details = row.details or {}
    status = effective_status(row, datetime.now(UTC))
    return {
        "id": row.id,
        "claimId": row.claim_id,
        "status": status,
        "recommendation": row.recommendation,
        "confidence": row.confidence,
        "confidenceBand": band_of(row),
        "suggestedAmount": row.suggested_amount,
        "summary": row.summary,
        "decisionReason": row.decision_reason,
        "findings": findings_of(details),
        "amountBreakdown": details.get("amountBreakdown", []),
        "computedPayable": details.get("computedPayable"),
        "ruleChecks": details.get("ruleChecks", []),
        "documentFindings": details.get("documentFindings", []),
        "missingInformation": details.get("missingInformation", []),
        "redFlags": red_flags_of(details),
        "sources": details.get("sources", {}),
        "wording": details.get("wording", []),
        "claimant": details.get("claimant"),
        "history": details.get("history"),
        "model": row.model,
        "error": row.error or ("TIMED_OUT" if status == "FAILED" and row.status == "PENDING" else None),
        "stale": status == "COMPLETED" and is_stale(row, current_doc_ids),
        "reviewDecision": row.review_decision,
        "reviewNote": row.review_note,
        "reviewedBy": row.reviewed_by,
        "reviewedAt": row.reviewed_at,
        "createdAt": row.created_at,
        "completedAt": row.completed_at,
    }


async def _latest(session: Db, claim_id: uuid.UUID) -> ClaimAssessmentRow | None:
    return (
        await session.scalars(
            select(ClaimAssessmentRow)
            .where(ClaimAssessmentRow.claim_id == claim_id)
            .order_by(ClaimAssessmentRow.created_at.desc())
            .limit(1)
        )
    ).first()


async def _doc_ids(session: Db, claim_id: uuid.UUID) -> set[str]:
    ids = await session.scalars(select(ClaimDocumentRow.id).where(ClaimDocumentRow.claim_id == claim_id))
    return {str(i) for i in ids}


@router.post("/claims/{claim_id}/assessments", status_code=202, responses={403: {"description": "Forbidden"}, 404: {"description": "Claim not found"}, 409: {"description": "ASSESSMENT_IN_PROGRESS"}, 422: {"description": "NO_DOCUMENTS or CLAIM_CLOSED"}})
async def request_assessment(claim_id: uuid.UUID, request: Request, caller: User, session: Db):
    row = await session.get(ClaimRow, claim_id, with_for_update=True)  # serialises concurrent requests
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    owner = caller.role == "CUSTOMER" and row.customer_id == uuid.UUID(caller.sub)
    if not (owner or caller.role == "ADMIN"):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    if row.status not in ("SUBMITTED", "UNDER_REVIEW"):
        raise HTTPException(status_code=422, detail="CLAIM_CLOSED")
    doc_ids = await _doc_ids(session, claim_id)
    if not doc_ids:
        raise HTTPException(status_code=422, detail="NO_DOCUMENTS")
    now = datetime.now(UTC)
    latest = await _latest(session, claim_id)
    if latest is not None and effective_status(latest, now) == "PENDING":
        raise HTTPException(status_code=409, detail="ASSESSMENT_IN_PROGRESS")
    if row.status == "SUBMITTED":  # review has started; not a decision (BR-12)
        row.status = "UNDER_REVIEW"
        row.updated_at = now
        row.version += 1
    assessment = ClaimAssessmentRow(
        id=uuid.uuid4(), claim_id=claim_id, status="PENDING", details={}, document_ids=sorted(doc_ids),
        requested_by=uuid.UUID(caller.sub), created_at=now,
    )
    session.add(assessment)
    add_event(session, claim_id, "REVIEW_STARTED", caller, status=row.status)
    await session.commit()
    await request.app.state.assessments.start(assessment.id, bearer(request))
    if caller.role == "CUSTOMER":
        await session.refresh(assessment)
        status = effective_status(assessment, datetime.now(UTC))
        return JSONResponse({"id": str(assessment.id), "claimId": str(claim_id), "status": status}, status_code=202)
    await session.refresh(assessment)
    return assessment_view(assessment, doc_ids)


@router.get("/claims/{claim_id}/assessments/latest", responses={403: {"description": "Staff only"}, 404: {"description": "No assessment"}})
async def latest_assessment(claim_id: uuid.UUID, caller: User, session: Db):
    if caller.role not in ("AGENT", "ADMIN"):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    row = await session.get(ClaimRow, claim_id)
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    if not can_view(caller, row):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    latest = await _latest(session, claim_id)
    if latest is None:
        raise HTTPException(status_code=404, detail="ASSESSMENT_NOT_FOUND")
    return assessment_view(latest, await _doc_ids(session, claim_id))


@router.post("/claims/{claim_id}/assessments/{assessment_id}/review", responses={403: {"description": "Admin only"}, 404: {"description": "Not found"}, 409: {"description": "Not reviewable / stale / already reviewed"}, 422: {"description": "Note missing or amount too high"}})
async def review_assessment(
    claim_id: uuid.UUID, assessment_id: uuid.UUID, body: AssessmentReviewRequest, caller: User, session: Db
):
    if caller.role != "ADMIN":
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    claim = await session.get(ClaimRow, claim_id, with_for_update=True)
    assessment = await session.get(ClaimAssessmentRow, assessment_id)
    if claim is None or assessment is None or assessment.claim_id != claim_id:
        raise HTTPException(status_code=404, detail="ASSESSMENT_NOT_FOUND")
    latest = await _latest(session, claim_id)
    now = datetime.now(UTC)
    if latest is None or latest.id != assessment.id or effective_status(assessment, now) != "COMPLETED":
        raise HTTPException(status_code=409, detail="ASSESSMENT_NOT_REVIEWABLE")
    if assessment.review_decision:
        raise HTTPException(status_code=409, detail="ASSESSMENT_ALREADY_REVIEWED")
    doc_ids = await _doc_ids(session, claim_id)
    note = (body.note or "").strip() or None

    if body.decision == "OVERRIDE":
        if not note:
            raise HTTPException(status_code=422, detail="DECISION_INCOMPLETE")
        assessment.review_decision = "OVERRIDDEN"
    else:
        if is_stale(assessment, doc_ids):
            raise HTTPException(status_code=409, detail="ASSESSMENT_STALE")
        reason = note or assessment.decision_reason
        if assessment.recommendation == "APPROVE":
            amount = body.approvedAmount or assessment.suggested_amount or claim.claimed_amount
            await _check_cover(session, claim, assessment, amount)
            apply_transition(claim, "APPROVED", caller.sub, reason, amount)
            add_event(session, claim_id, "STATUS_CHANGED", caller, status="APPROVED", note=reason)
        elif assessment.recommendation == "REJECT":
            apply_transition(claim, "REJECTED", caller.sub, reason)
            add_event(session, claim_id, "STATUS_CHANGED", caller, status="REJECTED", note=reason)
        elif assessment.recommendation in INFO_RECOMMENDATIONS:
            items = list((assessment.details or {}).get("missingInformation") or [])
            add_event(session, claim_id, "INFO_REQUESTED", caller, note="; ".join(items) or reason)
        assessment.review_decision = "ACCEPTED"
    assessment.review_note = note
    assessment.reviewed_by = uuid.UUID(caller.sub)
    assessment.reviewed_at = now
    await session.commit()
    await session.refresh(claim)
    await session.refresh(assessment)
    docs = (await documents_by_claim(session, [claim_id]))[claim_id]
    return {"claim": claim_view(claim, docs, assessment), "assessment": assessment_view(assessment, doc_ids)}


async def _check_cover(session: Db, claim: ClaimRow, assessment: ClaimAssessmentRow, amount: int) -> None:
    """BR-6: approved ≤ min(claimed, remaining cover). Cover is re-read from this policy's decided claims."""
    sum_insured = ((assessment.details or {}).get("facts") or {}).get("sumInsured")
    if sum_insured is None:
        return  # policy was unavailable during assessment; apply_transition still caps at the claimed amount
    used = await session.scalar(
        select(func.coalesce(func.sum(ClaimRow.approved_amount), 0)).where(
            ClaimRow.policy_id == claim.policy_id,
            ClaimRow.status.in_(("APPROVED", "PAID")),
            ClaimRow.id != claim.id,
        )
    )
    if amount > int(sum_insured) - int(used or 0):
        raise HTTPException(status_code=422, detail="AMOUNT_EXCEEDS_COVER")
