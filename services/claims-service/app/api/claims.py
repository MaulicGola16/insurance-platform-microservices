import uuid
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Principal, require_user
from app.models.claim import ClaimAssessmentRow, ClaimDocumentRow, ClaimEventRow, ClaimRow
from app.schemas.claim import ClaimRequest, StatusRequest
from app.services.assessment import effective_status
from app.services.clients import DependencyError
from app.services.doc_types import DOC_TYPES, required_documents
from app.services.object_store import StorageError
from app.services.storage_keys import storage_key

router = APIRouter(tags=["claims"])
CLAIM_NOT_FOUND = "Claim not found"
FORBIDDEN = "Forbidden"

User = Annotated[Principal, Depends(require_user)]


def detect_content_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


async def db(request: Request):
    session_factory = request.app.state.sessions
    async with session_factory() as session:
        yield session


Db = Annotated[AsyncSession, Depends(db)]


def bearer(request: Request) -> str:
    return request.headers.get("authorization", "")[7:].strip()


def can_view(caller: Principal, row: ClaimRow) -> bool:
    """BR-9: CUSTOMER own claims, AGENT assigned claims, ADMIN all."""
    if caller.role == "CUSTOMER":
        return row.customer_id == uuid.UUID(caller.sub)
    if caller.role == "AGENT":
        return row.agent_id == uuid.UUID(caller.sub)
    return caller.role == "ADMIN"


def assessment_status(assessment: ClaimAssessmentRow | None, now: datetime) -> str:
    """Customer-safe progress (BR-15). Never exposes the verdict."""
    if assessment is None:
        return "NONE"
    status = effective_status(assessment, now)
    if status in ("PENDING", "FAILED"):
        return status
    return "REVIEWED" if assessment.review_decision else "AWAITING_REVIEW"


INFO_RECOMMENDATIONS = ("NEEDS_MORE_INFO", "INSUFFICIENT_EVIDENCE")


def add_event(
    session: AsyncSession,
    claim_id: uuid.UUID,
    kind: str,
    caller: Principal | None,
    *,
    status: str | None = None,
    note: str | None = None,
    visible: bool = True,
) -> None:
    """Claim timeline entry (BR-19), written in the same transaction as the change it describes."""
    session.add(ClaimEventRow(
        id=uuid.uuid4(), claim_id=claim_id, kind=kind, status=status, note=note, visible_to_customer=visible,
        actor_id=uuid.UUID(caller.sub) if caller else None, actor_role=caller.role if caller else "SYSTEM",
        created_at=datetime.now(UTC),
    ))


def requested_information(assessment: ClaimAssessmentRow | None) -> list[str]:
    """Only what a human accepted (ACCEPTED NEEDS_MORE_INFO / INSUFFICIENT_EVIDENCE) reaches the customer."""
    if assessment and assessment.review_decision == "ACCEPTED" and assessment.recommendation in INFO_RECOMMENDATIONS:
        items = list((assessment.details or {}).get("missingInformation") or [])
        return items or ([assessment.review_note] if assessment.review_note else [])
    return []


def claim_view(
    row: ClaimRow,
    documents: list[ClaimDocumentRow] | None = None,
    assessment: ClaimAssessmentRow | None = None,
) -> dict[str, Any]:
    docs = documents or []
    return {
        "id": row.id,
        "claimNumber": row.claim_number,
        "policyId": row.policy_id,
        "customerId": row.customer_id,
        "incidentDate": row.incident_date,
        "claimedAmount": row.claimed_amount,
        "approvedAmount": row.approved_amount,
        "currency": row.currency,
        "description": row.description,
        "status": row.status,
        "decisionReason": row.decision_reason,
        "documents": [{
            "id": d.id, "fileName": d.file_name, "contentType": d.content_type, "docType": d.doc_type or "OTHER",
            "sizeBytes": d.size_bytes, "uploadedAt": d.uploaded_at,
        } for d in docs],
        "productType": row.product_type,
        "requiredDocuments": required_documents(row.product_type, [d.doc_type for d in docs]),
        "assessmentStatus": assessment_status(assessment, datetime.now(UTC)),
        "requestedInformation": requested_information(assessment),
        "createdAt": row.created_at,
        "updatedAt": row.updated_at,
    }


async def latest_assessments(session: AsyncSession, claim_ids: list[uuid.UUID]) -> dict[uuid.UUID, ClaimAssessmentRow]:
    if not claim_ids:
        return {}
    rows = (
        await session.scalars(
            select(ClaimAssessmentRow)
            .where(ClaimAssessmentRow.claim_id.in_(claim_ids))
            .order_by(ClaimAssessmentRow.created_at.desc())
        )
    ).all()
    latest: dict[uuid.UUID, ClaimAssessmentRow] = {}
    for r in rows:
        latest.setdefault(r.claim_id, r)
    return latest


async def documents_by_claim(session: AsyncSession, claim_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[ClaimDocumentRow]]:
    found: dict[uuid.UUID, list[ClaimDocumentRow]] = {cid: [] for cid in claim_ids}
    if claim_ids:
        rows = (
            await session.scalars(
                select(ClaimDocumentRow)
                .where(ClaimDocumentRow.claim_id.in_(claim_ids))
                .order_by(ClaimDocumentRow.uploaded_at)
            )
        ).all()
        for d in rows:
            found[d.claim_id].append(d)
    return found


async def require_verified_kyc(request: Request, customer_id: str) -> None:
    """BR-16 (ADR-0008): a claim can only be filed by a customer whose KYC is VERIFIED. Fails closed."""
    kyc = request.app.state.kyc
    if not kyc.enabled:
        return
    try:
        status = await kyc.status(customer_id)
    except DependencyError:
        raise HTTPException(status_code=503, detail="KYC_SERVICE_UNAVAILABLE") from None
    if not status.get("verified"):
        raise HTTPException(status_code=409, detail="KYC_NOT_VERIFIED")


async def validate_policy(request: Request, customer_id: str, body: ClaimRequest) -> str | None:
    """BR-1..BR-3: only the owner files, on an ACTIVE policy, for an incident in the policy period, within cover."""
    try:
        policy = await request.app.state.policies.get(str(body.policyId))
    except DependencyError:
        raise HTTPException(status_code=503, detail="DEPENDENCY_UNAVAILABLE") from None
    if policy is None:
        raise HTTPException(status_code=404, detail="POLICY_NOT_FOUND")
    if policy.customer_id != customer_id:
        raise HTTPException(status_code=403, detail="NOT_POLICY_OWNER")
    if policy.status != "ACTIVE":
        raise HTTPException(status_code=422, detail="POLICY_NOT_ACTIVE")
    today = datetime.now(UTC).date()
    if body.incidentDate > today or (policy.start_date and body.incidentDate < policy.start_date) or (
        policy.end_date and body.incidentDate > policy.end_date
    ):
        raise HTTPException(status_code=422, detail="INCIDENT_OUT_OF_PERIOD")
    if body.claimedAmount > policy.sum_insured:
        raise HTTPException(status_code=422, detail="AMOUNT_EXCEEDS_COVER")
    return policy.product_type


async def product_type_of(request: Request, policy_id: uuid.UUID) -> str | None:
    """Best effort: the checklist needs the product; the claim must not fail if policy-service is down."""
    try:
        policy = await request.app.state.policies.get(str(policy_id))
    except DependencyError:
        return None
    return policy.product_type if policy else None


@router.post("/claims", status_code=201, responses={403: {"description": "Only customers may file claims"}})
async def create_claim(body: ClaimRequest, request: Request, caller: User, session: Db):
    if caller.role != "CUSTOMER":
        raise HTTPException(status_code=403, detail="Only customers can file claims")
    await require_verified_kyc(request, caller.sub)
    product_type = await validate_policy(request, caller.sub, body)
    year = datetime.now(UTC).year
    row = ClaimRow(
        claim_number=f"CLM-{year}-{uuid.uuid4().int % 1000000:06d}", policy_id=body.policyId,
        customer_id=uuid.UUID(caller.sub), incident_date=body.incidentDate,
        claimed_amount=body.claimedAmount, description=body.description,
        product_type=product_type,
    )
    session.add(row)
    await session.flush()
    add_event(session, row.id, "FILED", caller, status="SUBMITTED")
    await session.commit()
    await session.refresh(row)
    return claim_view(row)


@router.get("/claims")
async def list_claims(caller: User, session: Db, status: str | None = None, page: int = 0, size: int = 20):
    stmt = select(ClaimRow)
    if caller.role == "CUSTOMER":
        stmt = stmt.where(ClaimRow.customer_id == uuid.UUID(caller.sub))
    elif caller.role == "AGENT":
        stmt = stmt.where(ClaimRow.agent_id == uuid.UUID(caller.sub))
    if status:
        stmt = stmt.where(ClaimRow.status == status)
    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = await session.scalar(count_stmt)
    rows = (await session.scalars(stmt.order_by(ClaimRow.created_at.desc()).offset(page * size).limit(size))).all()
    ids = [r.id for r in rows]
    docs = await documents_by_claim(session, ids)
    assessments = await latest_assessments(session, ids)
    items = [claim_view(r, docs[r.id], assessments.get(r.id)) for r in rows]
    return {"items": items, "page": page, "size": size, "total": int(total or 0)}


@router.get("/claims/{claim_id}", responses={403: {"description": "Forbidden"}, 404: {"description": "Claim not found"}})
async def get_claim(claim_id: uuid.UUID, request: Request, caller: User, session: Db):
    row = await session.get(ClaimRow, claim_id)
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    if not can_view(caller, row):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    if row.product_type is None and (product := await product_type_of(request, row.policy_id)):
        row.product_type = product  # claims filed before product types were stored
        await session.commit()
        await session.refresh(row)
    docs = (await documents_by_claim(session, [claim_id]))[claim_id]
    return claim_view(row, docs, (await latest_assessments(session, [claim_id])).get(claim_id))


@router.post("/claims/{claim_id}/documents", status_code=201, responses={400: {"description": "Unknown docType"}, 403: {"description": "Forbidden"}, 404: {"description": "Claim not found"}, 413: {"description": "File too large"}, 415: {"description": "Unsupported media type"}, 422: {"description": "Claim closed or document limit reached"}})
async def upload_document(
    claim_id: uuid.UUID,
    request: Request,
    caller: User,
    session: Db,
    file: Annotated[UploadFile, File(...)],
    doc_type: Annotated[str, Form(alias="docType")] = "OTHER",
):
    if doc_type not in DOC_TYPES:
        raise HTTPException(status_code=400, detail="VALIDATION_ERROR")
    row = await session.get(ClaimRow, claim_id)
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    if caller.role != "ADMIN" and row.customer_id != uuid.UUID(caller.sub):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    if row.status not in ("SUBMITTED", "UNDER_REVIEW"):
        raise HTTPException(status_code=422, detail="CLAIM_CLOSED")
    count = await session.scalar(select(func.count()).select_from(ClaimDocumentRow).where(ClaimDocumentRow.claim_id == claim_id))
    if int(count or 0) >= 5:
        raise HTTPException(status_code=422, detail="TOO_MANY_DOCUMENTS")
    data = await file.read(10485761)
    if len(data) > request.app.state.settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="FILE_TOO_LARGE")
    content_type = detect_content_type(data)
    if content_type is None:
        raise HTTPException(status_code=415, detail="UNSUPPORTED_MEDIA_TYPE")
    ext = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}[content_type]
    document_id = uuid.uuid4()
    key = f"claims/{claim_id}/{document_id}.{ext}"  # BR-8: server-generated name only
    try:
        await request.app.state.store.put(key, data, content_type)
    except StorageError:
        raise HTTPException(status_code=503, detail="STORAGE_UNAVAILABLE") from None
    doc = ClaimDocumentRow(
        id=document_id, claim_id=claim_id, file_name=file.filename or "document",
        content_type=content_type, size_bytes=len(data), storage_path=key, doc_type=doc_type,
        uploaded_at=datetime.now(UTC),
    )
    session.add(doc)
    add_event(session, claim_id, "DOCUMENT_ADDED", caller, note=doc.file_name)
    await session.commit()
    return {
        "id": doc.id, "fileName": doc.file_name, "contentType": doc.content_type, "docType": doc.doc_type,
        "sizeBytes": doc.size_bytes, "uploadedAt": doc.uploaded_at,
    }


@router.get("/claims/{claim_id}/documents/{document_id}", responses={403: {"description": "Forbidden"}, 404: {"description": "Document not found"}})
async def download_document(
    claim_id: uuid.UUID, document_id: uuid.UUID, request: Request, caller: User, session: Db
):
    row = await session.get(ClaimRow, claim_id)
    doc = await session.get(ClaimDocumentRow, document_id)
    if row is None or doc is None or doc.claim_id != claim_id:
        raise HTTPException(status_code=404, detail="Document not found")
    if not can_view(caller, row):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    try:
        key = storage_key(doc.storage_path, request.app.state.settings.document_storage_path)
        data = await request.app.state.store.get(key)
    except ValueError:
        data = None
    except StorageError:
        raise HTTPException(status_code=503, detail="STORAGE_UNAVAILABLE") from None
    if data is None:
        raise HTTPException(status_code=404, detail="Document not found")
    disposition = f"attachment; filename*=utf-8''{quote(doc.file_name)}"
    return Response(data, media_type=doc.content_type, headers={"Content-Disposition": disposition, "X-Content-Type-Options": "nosniff"})


ALLOWED = {"SUBMITTED": {"UNDER_REVIEW", "REJECTED"}, "UNDER_REVIEW": {"APPROVED", "REJECTED"}, "APPROVED": {"PAID"}}


def apply_transition(
    row: ClaimRow, status: str, actor: str, reason: str | None = None, approved_amount: int | None = None
) -> None:
    """BR-5/BR-6, shared by the manual status endpoint and an accepted AI verdict."""
    if status not in ALLOWED.get(row.status, set()):
        raise HTTPException(status_code=409, detail="INVALID_STATE")
    if status in ("APPROVED", "REJECTED") and not reason:
        raise HTTPException(status_code=422, detail="DECISION_INCOMPLETE")
    if status == "APPROVED":
        if approved_amount is None:
            raise HTTPException(status_code=422, detail="DECISION_INCOMPLETE")
        if approved_amount > row.claimed_amount:
            raise HTTPException(status_code=422, detail="AMOUNT_EXCEEDS_COVER")
        row.approved_amount = approved_amount
    now = datetime.now(UTC)
    row.status = status
    row.decision_reason = reason
    row.decided_by = uuid.UUID(actor)
    row.decided_at = now
    row.updated_at = now
    row.version += 1


@router.patch("/claims/{claim_id}/status", responses={403: {"description": "Admin role required"}, 404: {"description": "Claim not found"}, 409: {"description": "Invalid state transition"}, 422: {"description": "Decision incomplete or amount exceeds cover"}})
async def update_status(claim_id: uuid.UUID, body: StatusRequest, caller: User, session: Db):
    if caller.role != "ADMIN":
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    row = await session.get(ClaimRow, claim_id)
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    apply_transition(row, body.status, caller.sub, body.reason, body.approvedAmount)
    add_event(session, claim_id, "STATUS_CHANGED", caller, status=body.status, note=body.reason)
    await session.commit()
    await session.refresh(row)
    return claim_view(row)
