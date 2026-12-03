"""Thin routers for /knowledge/** — rules live in KnowledgeService."""

import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile

from app.core import errors
from app.core.security import Principal, require_admin, require_staff, require_user
from app.schemas.knowledge import (
    AnswerOut,
    AskRequest,
    Audience,
    DocType,
    DocumentOut,
    DocumentPage,
    ProductType,
    ReindexResult,
    SearchRequest,
    SearchResponse,
    SearchResult,
)
from app.services.knowledge_service import KnowledgeService

router = APIRouter(prefix="/knowledge", tags=["knowledge"])
READ_CHUNK = 1024 * 1024


def _svc(request: Request) -> KnowledgeService:
    svc: KnowledgeService = request.app.state.knowledge
    return svc


async def _read_limited(upload: UploadFile, limit: int) -> bytes:
    data = bytearray()
    while chunk := await upload.read(READ_CHUNK):
        data.extend(chunk)
        if len(data) > limit:
            raise errors.payload_too_large(limit)
    return bytes(data)


@router.post("/documents", status_code=201, response_model=DocumentOut, response_model_by_alias=True)
async def upload_document(
    request: Request,
    principal: Annotated[Principal, Depends(require_admin)],
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form(min_length=3, max_length=200)],
    doc_type: Annotated[DocType, Form(alias="docType")],
    audience: Annotated[Audience, Form()] = "PUBLIC",
    product_type: Annotated[ProductType | None, Form(alias="productType")] = None,
    plan_id: Annotated[uuid.UUID | None, Form(alias="planId")] = None,
) -> DocumentOut:
    data = await _read_limited(file, request.app.state.settings.max_upload_bytes)
    doc = await _svc(request).ingest(
        data=data,
        filename=file.filename,
        title=title,
        doc_type=doc_type,
        audience=audience,
        product_type=product_type,
        plan_id=plan_id,
        created_by=principal.sub,
    )
    return DocumentOut.model_validate(doc)


@router.get("/documents", response_model=DocumentPage, response_model_by_alias=True)
async def list_documents(
    request: Request,
    _p: Annotated[Principal, Depends(require_staff)],
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DocumentPage:
    docs, total = await _svc(request).list_documents(page, size)
    return DocumentPage(items=[DocumentOut.model_validate(d) for d in docs], total=total)


@router.get("/documents/{document_id}", response_model=DocumentOut, response_model_by_alias=True)
async def get_document(
    request: Request, document_id: uuid.UUID, _p: Annotated[Principal, Depends(require_staff)]
) -> DocumentOut:
    return DocumentOut.model_validate(await _svc(request).get_document(document_id))


@router.get("/documents/{document_id}/file")
async def download_document_file(
    request: Request, document_id: uuid.UUID, _p: Annotated[Principal, Depends(require_staff)]
) -> Response:
    doc, data = await _svc(request).get_file(document_id)
    pdf = (doc.storage_key or "").endswith(".pdf")
    stem = (doc.source_filename or "document").rsplit(".", 1)[0]
    name = quote(f"{stem}.{'pdf' if pdf else 'txt'}")
    return Response(
        data,
        media_type="application/pdf" if pdf else "text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{name}",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    request: Request, document_id: uuid.UUID, _p: Annotated[Principal, Depends(require_admin)]
) -> Response:
    await _svc(request).delete_document(document_id)
    return Response(status_code=204)


@router.post("/reindex", response_model=ReindexResult, response_model_by_alias=True)
async def reindex(request: Request, _p: Annotated[Principal, Depends(require_admin)]) -> ReindexResult:
    svc = _svc(request)
    count = await svc.reindex()
    return ReindexResult(reindexed_chunks=count, embedding_model=svc.embedder.model_id)


@router.post("/search", response_model=SearchResponse, response_model_by_alias=True)
async def search(
    request: Request, body: SearchRequest, principal: Annotated[Principal, Depends(require_user)]
) -> SearchResponse:
    hits = await _svc(request).search(principal, body.query, body.top_k, body.product_type, body.plan_id)
    return SearchResponse(results=[SearchResult.model_validate(h) for h in hits])


@router.post("/ask", response_model=AnswerOut, response_model_by_alias=True)
async def ask(
    request: Request, body: AskRequest, principal: Annotated[Principal, Depends(require_user)]
) -> AnswerOut:
    result = await _svc(request).ask(principal, body.question, body.product_type, body.plan_id)
    return AnswerOut.model_validate(result)
