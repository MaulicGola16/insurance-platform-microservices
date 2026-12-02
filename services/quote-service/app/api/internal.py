"""Service-to-service routes (T-19). Never routed by the gateway; SERVICE token from policy-service only."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.quotes import Svc
from app.core.security import Principal, require_policy_service
from app.schemas.quote import ConsumeRequest, Quote

router = APIRouter(prefix="/internal", tags=["internal"])


@router.post("/quotes/{quoteId}/consume", response_model=Quote)
async def consume_quote(
    quoteId: UUID,
    body: ConsumeRequest,
    _svc_caller: Annotated[Principal, Depends(require_policy_service)],
    svc: Svc,
) -> dict[str, Any]:
    return await svc.consume(quoteId, body.customerId)
