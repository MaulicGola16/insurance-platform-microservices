"""Underwriting queue (ADR-0011).

When a quote is above the automatic eligibility limits (ADR-0008), the customer can ask for a human review instead of
being refused. An ADMIN underwriter sees a deterministic risk summary and approves or declines with a note. An
APPROVED application makes that one quote eligible (policy-service passes the quoteId to the eligibility check).
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.kyc import _facts, _load, _rules, _sessions
from app.core.security import Principal, require_admin, require_customer
from app.models.kyc import UnderwritingRow
from app.services.ai_guardrails import mask_pii, validate_prompt
from app.services.kyc_rules import age_on, eligibility

router = APIRouter(tags=["underwriting"])
Customer = Annotated[Principal, Depends(require_customer)]
Admin = Annotated[Principal, Depends(require_admin)]


class UnderwritingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quoteId: uuid.UUID
    productType: Literal["HEALTH", "MOTOR", "LIFE"]
    sumInsured: int = Field(gt=0, le=2**53 - 1)
    age: int | None = Field(None, ge=0, le=120)
    note: str = Field("", max_length=500)


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["APPROVE", "DECLINE"]
    note: str = Field(min_length=3, max_length=1000)


def _iso(v: datetime | None) -> str | None:
    return v.astimezone(UTC).isoformat().replace("+00:00", "Z") if v else None


def view(r: UnderwritingRow, staff: bool = False) -> dict[str, Any]:
    out = {
        "id": str(r.id), "quoteId": str(r.quote_id), "productType": r.product_type, "sumInsured": r.sum_insured,
        "status": r.status, "decisionNote": r.decision_note, "createdAt": _iso(r.created_at),
        "decidedAt": _iso(r.decided_at), "reasons": r.reasons,
    }
    if staff:
        out |= {"customerId": str(r.customer_id), "age": r.age, "customerNote": r.customer_note,
                "riskSummary": r.risk_summary, "decidedBy": str(r.decided_by) if r.decided_by else None}
    return out


def risk_summary(facts: Any, product_type: str, sum_insured: int, age: int | None, rules: Any, today: Any) -> dict[str, Any]:
    """Deterministic facts for the underwriter (no AI): KYC, income multiple, verified age vs quoted age."""
    income = facts.annual_income
    verified_age = age_on(facts.date_of_birth, today) if facts.date_of_birth else None
    multiple = {"HEALTH": rules.multiple_health, "LIFE": rules.multiple_life}.get(product_type)
    return {
        "kycStatus": facts.status, "incomeVerified": facts.income_verified, "declaredIncome": income,
        "coverToIncome": round(sum_insured / income, 1) if income else None, "allowedMultiple": multiple,
        "quotedAge": age, "verifiedAge": verified_age,
        "ageMatches": None if age is None or verified_age is None else age == verified_age,
    }


@router.post("/kyc/me/underwriting", status_code=201)
async def request_review(request: Request, me: Customer, body: UnderwritingRequest) -> dict[str, Any]:
    note = ""
    if body.note.strip():
        check = validate_prompt(body.note, max_chars=500)
        if not check.allowed:
            raise HTTPException(status_code=422, detail="NOTE_REJECTED")
        note = check.masked
    cid = uuid.UUID(me.sub)
    p, _d, _c = await _load(_sessions(request), cid)
    facts, rules, today = _facts(p), _rules(request), datetime.now(UTC).date()
    result = eligibility(rules, facts, body.productType, body.sumInsured, body.age, today)
    if result["eligible"]:
        raise HTTPException(status_code=409, detail="ALREADY_ELIGIBLE")
    if any(r["code"] == "KYC_REQUIRED" for r in result["reasons"]):
        raise HTTPException(status_code=409, detail="KYC_REQUIRED_FIRST")
    async with _sessions(request).begin() as s:
        existing = await s.scalar(select(UnderwritingRow).where(
            UnderwritingRow.customer_id == cid, UnderwritingRow.quote_id == body.quoteId,
            UnderwritingRow.status.in_(("PENDING", "APPROVED"))))
        if existing is not None:
            return view(existing)
        row = UnderwritingRow(
            id=uuid.uuid4(), customer_id=cid, quote_id=body.quoteId, product_type=body.productType,
            sum_insured=body.sumInsured, age=body.age, reasons=result["reasons"],
            risk_summary=risk_summary(facts, body.productType, body.sumInsured, body.age, rules, today),
            customer_note=mask_pii(note) or None, status="PENDING", created_at=datetime.now(UTC),
        )
        s.add(row)
    return view(row)


@router.get("/kyc/me/underwriting")
async def my_reviews(request: Request, me: Customer) -> dict[str, Any]:
    async with _sessions(request)() as s:
        rows = (await s.scalars(select(UnderwritingRow).where(UnderwritingRow.customer_id == uuid.UUID(me.sub))
                                .order_by(UnderwritingRow.created_at.desc()))).all()
    return {"items": [view(r) for r in rows]}


@router.get("/kyc/underwriting")
async def queue(request: Request, _admin: Admin, status: str | None = Query(None, pattern="^(PENDING|APPROVED|DECLINED)$")) -> dict[str, Any]:
    stmt = select(UnderwritingRow).order_by(UnderwritingRow.created_at.desc()).limit(200)
    if status:
        stmt = stmt.where(UnderwritingRow.status == status)
    async with _sessions(request)() as s:
        rows = (await s.scalars(stmt)).all()
    return {"items": [view(r, staff=True) for r in rows]}


@router.post("/kyc/underwriting/{application_id}/decision")
async def decide(request: Request, admin: Admin, application_id: uuid.UUID, body: DecisionRequest) -> dict[str, Any]:
    async with _sessions(request).begin() as s:
        row = await s.get(UnderwritingRow, application_id, with_for_update=True)
        if row is None:
            raise HTTPException(status_code=404, detail="APPLICATION_NOT_FOUND")
        if row.status != "PENDING":
            raise HTTPException(status_code=409, detail="ALREADY_DECIDED")
        row.status = "APPROVED" if body.decision == "APPROVE" else "DECLINED"
        row.decision_note = body.note.strip()
        row.decided_by = uuid.UUID(admin.sub)
        row.decided_at = datetime.now(UTC)
    return view(row, staff=True)


async def approved_for(request: Request, customer_id: uuid.UUID, quote_id: uuid.UUID | None, sum_insured: int) -> bool:
    if quote_id is None:
        return False
    async with _sessions(request)() as s:
        row = await s.scalar(select(UnderwritingRow).where(
            UnderwritingRow.customer_id == customer_id, UnderwritingRow.quote_id == quote_id,
            UnderwritingRow.status == "APPROVED"))
    return row is not None and sum_insured <= row.sum_insured
