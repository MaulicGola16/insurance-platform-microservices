"""Pydantic models mirroring specs/contracts/openapi/payment.yaml. Requests forbid unknown fields."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Money = Annotated[int, Field(ge=1, le=2**53 - 1)]
Method = Literal["CARD", "UPI", "NETBANKING"]


class PaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policyId: UUID
    method: Method
    paymentToken: Annotated[str, Field(min_length=4, max_length=200)]


class RefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Money
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class Payment(BaseModel):
    id: UUID
    policyId: UUID
    customerId: UUID
    amount: Money
    currency: str
    method: Method
    status: Literal["PENDING", "SUCCEEDED", "FAILED"]
    gatewayRef: str | None = None
    failureReason: str | None = None
    refundedAmount: int
    createdAt: datetime
    updatedAt: datetime


class Refund(BaseModel):
    id: UUID
    paymentId: UUID
    amount: Money
    reason: str
    status: Literal["PENDING", "PROCESSED", "FAILED"]
    initiatedBy: str
    createdAt: datetime


class PaymentPage(BaseModel):
    items: list[Payment]
    page: int
    size: int
    total: int


class RefundList(BaseModel):
    items: list[Refund]
