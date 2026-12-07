"""Payment routes (payment.yaml). Thin: parse → service → respond."""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app.core.security import Principal, require_user
from app.schemas.payment import Payment, PaymentPage, PaymentRequest, Refund, RefundList, RefundRequest
from app.services.payment_service import PaymentService

router = APIRouter(prefix="/payments", tags=["payments"])

User = Annotated[Principal, Depends(require_user)]
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def service(request: Request) -> PaymentService:
    svc: PaymentService = request.app.state.payment_service
    return svc


Svc = Annotated[PaymentService, Depends(service)]


@router.post("", status_code=201, response_model=Payment)
async def pay(
    body: PaymentRequest, key: IdempotencyKey, caller: User, svc: Svc, response: Response
) -> dict[str, Any]:
    payment, replayed = await svc.pay(body, key, caller)
    if replayed:
        response.status_code = 200
    return payment


@router.get("", response_model=PaymentPage)
async def list_payments(
    caller: User,
    svc: Svc,
    policyId: Annotated[UUID | None, Query()] = None,
    status: Annotated[Literal["PENDING", "SUCCEEDED", "FAILED"] | None, Query()] = None,
    page: Annotated[int, Query(ge=0)] = 0,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    return await svc.list(caller, policyId, status, page, size)


@router.get("/{paymentId}", response_model=Payment)
async def get_payment(paymentId: UUID, caller: User, svc: Svc) -> dict[str, Any]:
    return await svc.get(paymentId, caller)


@router.get("/{paymentId}/refunds", response_model=RefundList)
async def list_refunds(paymentId: UUID, caller: User, svc: Svc) -> dict[str, Any]:
    return await svc.list_refunds(paymentId, caller)


@router.post("/{paymentId}/refunds", status_code=201, response_model=Refund)
async def create_refund(
    paymentId: UUID, body: RefundRequest, key: IdempotencyKey, caller: User, svc: Svc, response: Response
) -> dict[str, Any]:
    refund, replayed = await svc.create_refund(paymentId, body, key, caller)
    if replayed:
        response.status_code = 200
    return refund
