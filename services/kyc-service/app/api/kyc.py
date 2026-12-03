"""KYC endpoints (ADR-0008). Customers manage their own application; admins review; services ask for status."""

import re
import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

import structlog
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.security import Principal, require_admin, require_customer, require_service
from app.models.kyc import DOC_TYPES, EDITABLE, KycCheckRow, KycDocumentRow, KycProfileRow
from app.services.guardrail_events import GuardrailLog
from app.services.kyc_rules import (
    ID_LABELS,
    EligibilityRules,
    KycFacts,
    declared_problems,
    eligibility,
    id_hash,
    normalise_id,
    pan_name_hint,
)
from app.services.object_store import ObjectStore, StorageError
from app.services.verification import VerificationRunner, effective_status

router = APIRouter()

ALLOWED_TYPES = {"application/pdf": b"%PDF", "image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG"}
DOC_LABELS = {"ID_PROOF": "Photo ID", "INCOME_PROOF": "Income proof (Form 16 / ITR / salary slip)",
              "ADDRESS_PROOF": "Address proof"}
MAX_DOCS = 6
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]")


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(v: datetime | None) -> str | None:
    return v.astimezone(UTC).isoformat().replace("+00:00", "Z") if v else None


def _bearer(request: Request) -> str:
    return request.headers.get("authorization", "")[7:].strip()


def _sessions(request: Request) -> async_sessionmaker[Any]:
    return request.app.state.sessions


def _rules(request: Request) -> EligibilityRules:
    s = request.app.state.settings
    return EligibilityRules(s.kyc_free_limit_paise, s.income_proof_limit_paise, s.income_multiple_health,
                            s.income_multiple_life)


# ------------------------------------------------------------------------------------------------ schemas
class DetailsRequest(BaseModel):
    fullName: str = Field(min_length=2, max_length=100)
    dateOfBirth: date
    idType: Literal["PAN", "AADHAAR", "PASSPORT", "DRIVING_LICENCE", "VOTER_ID"]
    idNumber: str = Field(min_length=6, max_length=24)
    annualIncome: int | None = Field(None, ge=0, le=10**13)  # paise


class ReviewRequest(BaseModel):
    decision: Literal["APPROVE", "REJECT", "REQUEST_RESUBMIT"]
    note: str | None = Field(None, max_length=1000)
    incomeVerified: bool = False


# ------------------------------------------------------------------------------------------------ views
def document_view(d: KycDocumentRow) -> dict[str, Any]:
    return {"id": str(d.id), "docType": d.doc_type, "fileName": d.file_name, "contentType": d.content_type,
            "sizeBytes": d.size_bytes, "uploadedAt": _iso(d.uploaded_at)}


def required_documents(p: KycProfileRow | None, docs: list[KycDocumentRow]) -> list[dict[str, Any]]:
    have = {d.doc_type for d in docs}
    out = [{"docType": "ID_PROOF", "label": f"{ID_LABELS.get(p.id_type or '', 'Photo ID') if p else 'Photo ID'} (front side)",
            "required": True, "provided": "ID_PROOF" in have}]
    out.append({"docType": "INCOME_PROOF", "label": DOC_LABELS["INCOME_PROOF"],
                "required": False, "provided": "INCOME_PROOF" in have,
                "hint": "Needed for cover above ₹5,00,000"})
    out.append({"docType": "ADDRESS_PROOF", "label": DOC_LABELS["ADDRESS_PROOF"], "required": False,
                "provided": "ADDRESS_PROOF" in have})
    return out


def customer_view(p: KycProfileRow | None, docs: list[KycDocumentRow], check: KycCheckRow | None) -> dict[str, Any]:
    """Customer-safe: never the AI recommendation, confidence or findings (same rule as claims)."""
    status = p.status if p else "NOT_STARTED"
    return {
        "status": status,
        "fullName": p.full_name if p else None,
        "dateOfBirth": p.date_of_birth.isoformat() if p and p.date_of_birth else None,
        "idType": p.id_type if p else None,
        "idNumberLast4": p.id_last4 if p else None,
        "annualIncome": p.annual_income if p else None,
        "incomeVerified": bool(p and p.income_verified),
        "editable": status in EDITABLE,
        "reviewNote": p.review_note if p and status in ("REJECTED", "RESUBMIT_REQUIRED") else None,
        "submittedAt": _iso(p.submitted_at) if p else None,
        "verifiedAt": _iso(p.verified_at) if p else None,
        "documents": [document_view(d) for d in docs],
        "requiredDocuments": required_documents(p, docs),
    }


def _band(confidence: int | None) -> str | None:
    if confidence is None:
        return None
    return "HIGH" if confidence >= 80 else "MEDIUM" if confidence >= 55 else "LOW"


def check_view(c: KycCheckRow | None, now: datetime) -> dict[str, Any] | None:
    if c is None:
        return None
    details = c.details or {}
    return {
        "id": str(c.id), "status": effective_status(c, now), "recommendation": c.recommendation,
        "confidence": c.confidence, "confidenceBand": details.get("confidenceBand") or _band(c.confidence),
        "summary": c.summary, "model": c.model, "error": c.error,
        "findings": details.get("findings", []),
        "guidelines": details.get("guidelines", []),
        "redFlags": [f if isinstance(f, dict) else {"severity": "MEDIUM", "text": str(f)}
                     for f in details.get("redFlags", [])],
        "createdAt": _iso(c.created_at), "completedAt": _iso(c.completed_at),
    }


def admin_view(p: KycProfileRow, docs: list[KycDocumentRow], c: KycCheckRow | None, now: datetime) -> dict[str, Any]:
    return customer_view(p, docs, c) | {
        "customerId": str(p.customer_id),
        "reviewNote": p.review_note,
        "reviewedBy": str(p.reviewed_by) if p.reviewed_by else None,
        "reviewedAt": _iso(p.reviewed_at),
        "check": check_view(c, now),
        "updatedAt": _iso(p.updated_at),
    }


async def _load(sessions: async_sessionmaker[Any], customer_id: uuid.UUID) -> tuple[
    KycProfileRow | None, list[KycDocumentRow], KycCheckRow | None
]:
    async with sessions() as s:
        p = await s.get(KycProfileRow, customer_id)
        docs = list((await s.scalars(select(KycDocumentRow).where(KycDocumentRow.customer_id == customer_id)
                                     .order_by(KycDocumentRow.uploaded_at))).all())
        c = await s.scalar(select(KycCheckRow).where(KycCheckRow.customer_id == customer_id)
                           .order_by(KycCheckRow.created_at.desc()).limit(1))
    return p, docs, c


def _ensure_profile(p: KycProfileRow | None, customer_id: uuid.UUID, now: datetime) -> KycProfileRow:
    return p or KycProfileRow(customer_id=customer_id, status="NOT_STARTED", income_verified=False,
                              created_at=now, updated_at=now)


def _facts(p: KycProfileRow | None) -> KycFacts:
    if p is None:
        return KycFacts("NOT_STARTED", None, None, False)
    return KycFacts(p.status, p.date_of_birth, p.annual_income, p.income_verified)


# ------------------------------------------------------------------------------------------------ customer
Customer = Annotated[Principal, Depends(require_customer)]
Admin = Annotated[Principal, Depends(require_admin)]


@router.get("/kyc/me")
async def get_my_kyc(request: Request, me: Customer) -> dict[str, Any]:
    p, docs, c = await _load(_sessions(request), uuid.UUID(me.sub))
    return customer_view(p, docs, c)


@router.put("/kyc/me")
async def save_my_details(request: Request, me: Customer, body: DetailsRequest) -> dict[str, Any]:
    now = _now()
    problems = declared_problems(body.fullName, body.dateOfBirth, body.idType, body.idNumber, now.date())
    if problems:
        raise HTTPException(status_code=422, detail={"code": "VALIDATION_ERROR", "details": problems})
    pepper = request.app.state.settings.kyc_id_pepper
    cid = uuid.UUID(me.sub)
    async with _sessions(request).begin() as s:
        p = await s.get(KycProfileRow, cid, with_for_update=True)
        if p is not None and p.status not in EDITABLE:
            raise HTTPException(status_code=409, detail="KYC_LOCKED")
        if p is None:
            p = _ensure_profile(None, cid, now)
            s.add(p)
        p.full_name = " ".join(body.fullName.split())
        p.date_of_birth = body.dateOfBirth
        p.id_type = body.idType
        p.id_number_hash = id_hash(pepper, body.idType, body.idNumber)
        p.id_last4 = normalise_id(body.idNumber)[-4:]
        p.annual_income = body.annualIncome
        p.income_verified = False
        if p.status == "NOT_STARTED":
            p.status = "IN_PROGRESS"
        p.updated_at = now
    p2, docs, c = await _load(_sessions(request), cid)
    view = customer_view(p2, docs, c)
    hint = pan_name_hint(body.fullName, body.idNumber) if body.idType == "PAN" else None
    view["warnings"] = ["The 5th letter of an individual PAN is usually your surname's first letter."] \
        if hint is False else []
    return view


@router.post("/kyc/me/documents", status_code=201)
async def upload_my_document(
    request: Request, me: Customer, file: UploadFile = File(...), docType: str = Form(...)  # noqa: B008
) -> dict[str, Any]:
    if docType not in DOC_TYPES:
        raise HTTPException(status_code=400, detail="INVALID_DOC_TYPE")
    settings = request.app.state.settings
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="FILE_TOO_LARGE")
    content_type = next((t for t, magic in ALLOWED_TYPES.items() if data.startswith(magic)), None)
    if content_type is None or not data:
        raise HTTPException(status_code=415, detail="UNSUPPORTED_FILE_TYPE")
    cid = uuid.UUID(me.sub)
    now = _now()
    doc_id = uuid.uuid4()
    store: ObjectStore = request.app.state.store
    key = f"{cid}/{doc_id}"
    async with _sessions(request).begin() as s:
        p = await s.get(KycProfileRow, cid, with_for_update=True)
        if p is not None and p.status not in EDITABLE:
            raise HTTPException(status_code=409, detail="KYC_LOCKED")
        if p is None:
            p = _ensure_profile(None, cid, now)
            p.status = "IN_PROGRESS"
            s.add(p)
            await s.flush()
        count = await s.scalar(select(func.count()).select_from(KycDocumentRow)
                               .where(KycDocumentRow.customer_id == cid))
        if (count or 0) >= MAX_DOCS:
            raise HTTPException(status_code=409, detail="TOO_MANY_DOCUMENTS")
        await store.put(key, data, content_type)
        name = _SAFE_NAME.sub("_", file.filename or "document")[:120] or "document"
        row = KycDocumentRow(id=doc_id, customer_id=cid, doc_type=docType, file_name=name,
                             content_type=content_type, size_bytes=len(data), storage_key=key, uploaded_at=now)
        s.add(row)
        p.updated_at = now
    return document_view(row)


@router.delete("/kyc/me/documents/{document_id}", status_code=204)
async def delete_my_document(request: Request, me: Customer, document_id: uuid.UUID) -> Response:
    cid = uuid.UUID(me.sub)
    async with _sessions(request).begin() as s:
        p = await s.get(KycProfileRow, cid, with_for_update=True)
        doc = await s.get(KycDocumentRow, document_id)
        if doc is None or doc.customer_id != cid:
            raise HTTPException(status_code=404, detail="DOCUMENT_NOT_FOUND")
        if p is not None and p.status not in EDITABLE:
            raise HTTPException(status_code=409, detail="KYC_LOCKED")
        key = doc.storage_key
        await s.delete(doc)
    try:
        await request.app.state.store.delete(key)
    except Exception as e:  # noqa: BLE001 - orphaned blob is harmless; row is gone
        structlog.get_logger().warning("kyc.blob_delete_failed", error=type(e).__name__)
    return Response(status_code=204)


async def _download(request: Request, customer_id: uuid.UUID, document_id: uuid.UUID) -> Response:
    async with _sessions(request)() as s:
        doc = await s.get(KycDocumentRow, document_id)
    if doc is None or doc.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="DOCUMENT_NOT_FOUND")
    try:
        data = await request.app.state.store.get(doc.storage_key)
    except StorageError:
        raise HTTPException(status_code=503, detail="STORAGE_UNAVAILABLE") from None
    if data is None:
        raise HTTPException(status_code=404, detail="FILE_NOT_STORED")
    return Response(data, media_type=doc.content_type, headers={
        "Content-Disposition": f'attachment; filename="{doc.file_name}"', "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/kyc/me/documents/{document_id}")
async def download_my_document(request: Request, me: Customer, document_id: uuid.UUID) -> Response:
    return await _download(request, uuid.UUID(me.sub), document_id)


@router.post("/kyc/me/submit", status_code=202)
async def submit_my_kyc(request: Request, me: Customer) -> dict[str, Any]:
    cid = uuid.UUID(me.sub)
    now = _now()
    async with _sessions(request).begin() as s:
        p = await s.get(KycProfileRow, cid, with_for_update=True)
        if p is None or not p.full_name or not p.id_type:
            raise HTTPException(status_code=409, detail="DETAILS_MISSING")
        if p.status not in EDITABLE:
            raise HTTPException(status_code=409, detail="KYC_LOCKED")
        has_id = await s.scalar(select(func.count()).select_from(KycDocumentRow).where(
            KycDocumentRow.customer_id == cid, KycDocumentRow.doc_type == "ID_PROOF"))
        if not has_id:
            raise HTTPException(status_code=409, detail="ID_PROOF_MISSING")
        p.status = "SUBMITTED"
        p.submitted_at = now
        p.updated_at = now
        p.review_note = None
        check = KycCheckRow(id=uuid.uuid4(), customer_id=cid, status="PENDING", document_ids=[], created_at=now)
        s.add(check)
    runner: VerificationRunner = request.app.state.verification
    await runner.start(check.id, _bearer(request))
    p2, docs, c = await _load(_sessions(request), cid)
    return customer_view(p2, docs, c)


@router.get("/kyc/me/eligibility")
async def my_eligibility(
    request: Request, me: Customer,
    productType: Literal["HEALTH", "MOTOR", "LIFE"], sumInsured: int = Query(gt=0, le=2**53 - 1),
    age: int | None = Query(None, ge=0, le=120),
) -> dict[str, Any]:
    p, _docs, _c = await _load(_sessions(request), uuid.UUID(me.sub))
    return eligibility(_rules(request), _facts(p), productType, sumInsured, age, _now().date())


# ------------------------------------------------------------------------------------------------ admin
@router.get("/kyc/applications")
async def list_applications(
    request: Request, _admin: Admin,
    status: str | None = Query(None, pattern="^[A-Z_]{3,24}$"),
    page: int = Query(0, ge=0), size: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    q = select(KycProfileRow)
    count = select(func.count()).select_from(KycProfileRow)
    if status:
        q = q.where(KycProfileRow.status == status)
        count = count.where(KycProfileRow.status == status)
    async with _sessions(request)() as s:
        total = await s.scalar(count)
        rows = (await s.scalars(q.order_by(KycProfileRow.updated_at.desc()).offset(page * size).limit(size))).all()
    return {"items": [{
        "customerId": str(p.customer_id), "status": p.status, "fullName": p.full_name, "idType": p.id_type,
        "idNumberLast4": p.id_last4, "submittedAt": _iso(p.submitted_at), "updatedAt": _iso(p.updated_at),
    } for p in rows], "total": total or 0, "page": page, "size": size}


async def _audit_read(request: Request, admin: Principal, resource_type: str, resource_id: str, cid: str) -> None:
    glog: GuardrailLog = request.app.state.guardrails
    await glog.record("RECORD_ACCESS", "ALLOWED", actor_id=admin.sub, actor_role=admin.role,
                      resource_type=resource_type, resource_id=resource_id, detail={"customerId": cid})


@router.get("/kyc/applications/{customer_id}")
async def get_application(request: Request, admin: Admin, customer_id: uuid.UUID) -> dict[str, Any]:
    p, docs, c = await _load(_sessions(request), customer_id)
    if p is None:
        raise HTTPException(status_code=404, detail="KYC_NOT_FOUND")
    await _audit_read(request, admin, "KYC_PROFILE", str(customer_id), str(customer_id))
    return admin_view(p, docs, c, _now())


@router.get("/kyc/applications/{customer_id}/documents/{document_id}")
async def download_application_document(
    request: Request, admin: Admin, customer_id: uuid.UUID, document_id: uuid.UUID
) -> Response:
    response = await _download(request, customer_id, document_id)
    await _audit_read(request, admin, "KYC_DOCUMENT", str(document_id), str(customer_id))
    return response


@router.post("/kyc/applications/{customer_id}/checks", status_code=202)
async def rerun_check(request: Request, _admin: Admin, customer_id: uuid.UUID) -> dict[str, Any]:
    now = _now()
    async with _sessions(request).begin() as s:
        p = await s.get(KycProfileRow, customer_id, with_for_update=True)
        if p is None:
            raise HTTPException(status_code=404, detail="KYC_NOT_FOUND")
        if p.status != "AWAITING_REVIEW":
            raise HTTPException(status_code=409, detail="INVALID_STATE")
        latest = await s.scalar(select(KycCheckRow).where(KycCheckRow.customer_id == customer_id)
                                .order_by(KycCheckRow.created_at.desc()).limit(1))
        if latest is not None and effective_status(latest, now) == "PENDING":
            raise HTTPException(status_code=409, detail="CHECK_IN_PROGRESS")
        p.status = "SUBMITTED"
        p.updated_at = now
        check = KycCheckRow(id=uuid.uuid4(), customer_id=customer_id, status="PENDING", document_ids=[],
                            created_at=now)
        s.add(check)
    await request.app.state.verification.start(check.id, _bearer(request))
    p2, docs, c = await _load(_sessions(request), customer_id)
    assert p2 is not None
    return admin_view(p2, docs, c, _now())


@router.post("/kyc/applications/{customer_id}/review")
async def review_application(
    request: Request, admin: Admin, customer_id: uuid.UUID, body: ReviewRequest
) -> dict[str, Any]:
    now = _now()
    note = (body.note or "").strip() or None
    if body.decision != "APPROVE" and not note:
        raise HTTPException(status_code=422, detail="NOTE_REQUIRED")
    async with _sessions(request).begin() as s:
        p = await s.get(KycProfileRow, customer_id, with_for_update=True)
        if p is None:
            raise HTTPException(status_code=404, detail="KYC_NOT_FOUND")
        if p.status != "AWAITING_REVIEW":
            raise HTTPException(status_code=409, detail="INVALID_STATE")
        has_income_doc = await s.scalar(select(func.count()).select_from(KycDocumentRow).where(
            KycDocumentRow.customer_id == customer_id, KycDocumentRow.doc_type == "INCOME_PROOF"))
        if body.incomeVerified and (body.decision != "APPROVE" or not has_income_doc or not p.annual_income):
            raise HTTPException(status_code=422, detail="INCOME_NOT_VERIFIABLE")
        p.status = {"APPROVE": "VERIFIED", "REJECT": "REJECTED", "REQUEST_RESUBMIT": "RESUBMIT_REQUIRED"}[
            body.decision]
        p.income_verified = body.incomeVerified
        p.review_note = note
        p.reviewed_by = uuid.UUID(admin.sub)
        p.reviewed_at = now
        p.verified_at = now if body.decision == "APPROVE" else None
        p.updated_at = now
    p2, docs, c = await _load(_sessions(request), customer_id)
    assert p2 is not None
    return admin_view(p2, docs, c, now)


# ------------------------------------------------------------------------------------------------ internal
Service = Annotated[Principal, Depends(require_service)]


@router.get("/internal/kyc/{customer_id}")
async def internal_status(request: Request, _svc: Service, customer_id: uuid.UUID) -> dict[str, Any]:
    p, _d, _c = await _load(_sessions(request), customer_id)
    return {
        "customerId": str(customer_id),
        "status": p.status if p else "NOT_STARTED",
        "verified": bool(p and p.status == "VERIFIED"),
        "fullName": p.full_name if p and p.status == "VERIFIED" else None,
        "dateOfBirth": p.date_of_birth.isoformat() if p and p.status == "VERIFIED" and p.date_of_birth else None,
        "incomeVerified": bool(p and p.status == "VERIFIED" and p.income_verified),
    }


@router.get("/internal/kyc/{customer_id}/eligibility")
async def internal_eligibility(
    request: Request, _svc: Service, customer_id: uuid.UUID,
    productType: Literal["HEALTH", "MOTOR", "LIFE"], sumInsured: int = Query(gt=0, le=2**53 - 1),
    age: int | None = Query(None, ge=0, le=120),
    quoteId: uuid.UUID | None = None,
) -> dict[str, Any]:
    from app.api.underwriting import approved_for

    p, _d, _c = await _load(_sessions(request), customer_id)
    result = eligibility(_rules(request), _facts(p), productType, sumInsured, age, _now().date())
    if not result["eligible"] and await approved_for(request, customer_id, quoteId, sumInsured):
        result |= {"eligible": True, "tier": "UNDERWRITTEN", "reasons": []}  # a human approved this quote
    return result
