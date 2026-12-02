"""Public quote routes (T-18, T-20). Thin: parse → service → respond."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from app.core.security import Principal, optional_user, require_user
from app.schemas.quote import CompareRequest, CompareResponse, Quote, QuoteList, QuoteRequest
from app.services.quote_service import QuoteService

router = APIRouter(prefix="/quotes", tags=["quotes"])

OptionalUser = Annotated[Principal | None, Depends(optional_user)]
User = Annotated[Principal, Depends(require_user)]


def service(request: Request) -> QuoteService:
    svc: QuoteService = request.app.state.quote_service
    return svc


Svc = Annotated[QuoteService, Depends(service)]


@router.post("", status_code=201, response_model=Quote)
async def create_quote(body: QuoteRequest, caller: OptionalUser, svc: Svc) -> dict[str, Any]:
    return await svc.create(body, caller)


@router.get("", response_model=QuoteList)
async def list_quotes(
    caller: User, svc: Svc, customerId: Annotated[UUID | None, Query()] = None
) -> dict[str, Any]:
    return {"items": await svc.list_saved(caller, customerId)}


# registered before /{quoteId} so "compare" is never captured as an id (T-20)
@router.post("/compare", response_model=CompareResponse)
async def compare(body: CompareRequest, caller: OptionalUser, svc: Svc) -> dict[str, Any]:
    return await svc.compare(body.quoteIds, caller)


@router.get("/{quoteId}", response_model=Quote)
async def get_quote(quoteId: UUID, caller: OptionalUser, svc: Svc) -> dict[str, Any]:
    return await svc.get(quoteId, caller)


@router.delete("/{quoteId}", status_code=204)
async def delete_quote(quoteId: UUID, caller: User, svc: Svc) -> Response:
    await svc.delete(quoteId, caller)
    return Response(status_code=204)


@router.post("/{quoteId}/save", response_model=Quote)
async def save_quote(quoteId: UUID, caller: User, svc: Svc) -> dict[str, Any]:
    return await svc.save(quoteId, caller)
