import uuid
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Principal, require_user
from app.models.claim import ClaimDocumentRow, ClaimRow
from app.schemas.claim import ClaimRequest, StatusRequest
from app.services.object_store import StorageError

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

def storage_key(stored: str, local_root: str) -> str:
    """Object key for a document row. Rows written before the object store hold an absolute path."""
    path = PurePosixPath(stored)
    if path.is_absolute():
        return str(path.relative_to(PurePosixPath(local_root)))  # ValueError if outside the root
    return stored


async def db(request: Request):
    session_factory = request.app.state.sessions
    async with session_factory() as session:
        yield session

Db = Annotated[AsyncSession, Depends(db)]

def claim_view(row: ClaimRow, documents: list[ClaimDocumentRow] | None = None):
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
            "id": d.id, "fileName": d.file_name, "contentType": d.content_type,
            "sizeBytes": d.size_bytes, "uploadedAt": d.uploaded_at,
        } for d in (documents or [])],
        "createdAt": row.created_at,
        "updatedAt": row.updated_at,
    }

@router.post("/claims", status_code=201, responses={403: {"description": "Only customers may file claims"}})
async def create_claim(body: ClaimRequest, caller: User, session: Db):
    if caller.role != "CUSTOMER":
        raise HTTPException(status_code=403, detail="Only customers can file claims")
    year = datetime.now(UTC).year
    row = ClaimRow(
        claim_number=f"CLM-{year}-{uuid.uuid4().int % 1000000:06d}", policy_id=body.policyId,
        customer_id=uuid.UUID(caller.sub), incident_date=body.incidentDate,
        claimed_amount=body.claimedAmount, description=body.description,
    )
    session.add(row)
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
    return {"items": [claim_view(r) for r in rows], "page": page, "size": size, "total": int(total or 0)}

@router.get("/claims/{claim_id}", responses={403: {"description": "Forbidden"}, 404: {"description": "Claim not found"}})
async def get_claim(claim_id: uuid.UUID, caller: User, session: Db):
    row = await session.get(ClaimRow, claim_id)
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    if caller.role == "CUSTOMER" and row.customer_id != uuid.UUID(caller.sub):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    if caller.role == "AGENT" and row.agent_id != uuid.UUID(caller.sub):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    docs = (await session.scalars(select(ClaimDocumentRow).where(ClaimDocumentRow.claim_id == claim_id))).all()
    return claim_view(row, list(docs))

@router.post("/claims/{claim_id}/documents", status_code=201, responses={403: {"description": "Forbidden"}, 404: {"description": "Claim not found"}, 413: {"description": "File too large"}, 415: {"description": "Unsupported media type"}, 422: {"description": "Claim closed or document limit reached"}})
async def upload_document(claim_id: uuid.UUID, request: Request, caller: User, session: Db, file: Annotated[UploadFile, File(...)]):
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
    ext = {"application/pdf":"pdf", "image/jpeg":"jpg", "image/png":"png"}[content_type]
    document_id = uuid.uuid4()
    key = f"claims/{claim_id}/{document_id}.{ext}"  # BR-8: server-generated name only
    try:
        await request.app.state.store.put(key, data, content_type)
    except StorageError:
        raise HTTPException(status_code=503, detail="STORAGE_UNAVAILABLE") from None
    doc = ClaimDocumentRow(
        id=document_id, claim_id=claim_id, file_name=file.filename or "document",
        content_type=content_type, size_bytes=len(data), storage_path=key,
    )
    session.add(doc)
    await session.commit()
    return {"id": doc.id, "fileName": doc.file_name, "contentType": doc.content_type, "sizeBytes": doc.size_bytes, "uploadedAt": doc.uploaded_at}

@router.get("/claims/{claim_id}/documents/{document_id}", responses={403: {"description": "Forbidden"}, 404: {"description": "Document not found"}})
async def download_document(
    claim_id: uuid.UUID, document_id: uuid.UUID, request: Request, caller: User, session: Db
):
    row = await session.get(ClaimRow, claim_id)
    doc = await session.get(ClaimDocumentRow, document_id)
    if row is None or doc is None or doc.claim_id != claim_id:
        raise HTTPException(status_code=404, detail="Document not found")
    if caller.role == "CUSTOMER" and row.customer_id != uuid.UUID(caller.sub):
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

@router.patch("/claims/{claim_id}/status", responses={403: {"description": "Admin role required"}, 404: {"description": "Claim not found"}, 409: {"description": "Invalid state transition"}, 422: {"description": "Decision incomplete or amount exceeds cover"}})
async def update_status(claim_id: uuid.UUID, body: StatusRequest, caller: User, session: Db):
    if caller.role != "ADMIN":
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    row = await session.get(ClaimRow, claim_id)
    if row is None:
        raise HTTPException(status_code=404, detail=CLAIM_NOT_FOUND)
    allowed = {"SUBMITTED": {"UNDER_REVIEW", "REJECTED"}, "UNDER_REVIEW": {"APPROVED", "REJECTED"}, "APPROVED": {"PAID"}}
    if body.status not in allowed.get(row.status, set()):
        raise HTTPException(status_code=409, detail="INVALID_STATE")
    if body.status in ("APPROVED", "REJECTED") and not body.reason:
        raise HTTPException(status_code=422, detail="DECISION_INCOMPLETE")
    if body.status == "APPROVED":
        if body.approvedAmount is None:
            raise HTTPException(status_code=422, detail="DECISION_INCOMPLETE")
        if body.approvedAmount > row.claimed_amount:
            raise HTTPException(status_code=422, detail="AMOUNT_EXCEEDS_COVER")
        row.approved_amount = body.approvedAmount
    row.status = body.status
    row.decision_reason = body.reason
    row.decided_by = uuid.UUID(caller.sub)
    row.decided_at = datetime.now(UTC)
    row.updated_at = datetime.now(UTC)
    row.version += 1
    await session.commit()
    await session.refresh(row)
    return claim_view(row)
