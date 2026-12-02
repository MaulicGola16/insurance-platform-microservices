"""Pydantic models mirroring specs/contracts/openapi/policy.yaml. Requests forbid unknown fields."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.policy import PolicyRow

PolicyStatus = Literal["PENDING_PAYMENT", "ACTIVE", "EXPIRED", "CANCELLED"]


class Nominee(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=200)]
    relationship: Annotated[str, Field(min_length=1, max_length=100)]


class PurchaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quoteId: UUID
    customerId: UUID | None = None
    nominee: Nominee | None = None


class RenewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quoteId: UUID


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class Policy(BaseModel):
    id: UUID
    policyNumber: str | None
    customerId: UUID
    agentId: UUID | None
    quoteId: UUID
    productType: Literal["HEALTH", "MOTOR", "LIFE"]
    productId: str
    planId: UUID
    planName: str
    sumInsured: int
    premiumAmount: int
    currency: str
    termMonths: int
    startDate: date | None
    endDate: date | None
    status: PolicyStatus
    previousPolicyId: UUID | None
    documentUrl: str | None
    paymentDueBy: datetime | None
    cancellationReason: str | None
    nominee: Nominee | None
    createdAt: datetime
    updatedAt: datetime

    @classmethod
    def of(cls, p: PolicyRow) -> "Policy":
        return cls(
            id=p.id,
            policyNumber=p.policy_number,
            customerId=p.customer_id,
            agentId=p.agent_id,
            quoteId=p.quote_id,
            productType=p.product_type,  # type: ignore[arg-type]
            productId=p.product_id,
            planId=p.plan_id,
            planName=p.plan_name,
            sumInsured=p.sum_insured,
            premiumAmount=p.premium_amount,
            currency=p.currency,
            termMonths=p.term_months,
            startDate=p.start_date,
            endDate=p.end_date,
            status=p.status,  # type: ignore[arg-type]
            previousPolicyId=p.previous_policy_id,
            documentUrl=f"/policies/{p.id}/document" if p.document_path else None,
            paymentDueBy=p.payment_due_by if p.status == "PENDING_PAYMENT" else None,
            cancellationReason=p.cancellation_reason,
            nominee=Nominee(name=p.nominee_name, relationship=p.nominee_relationship or "")
            if p.nominee_name
            else None,
            createdAt=p.created_at,
            updatedAt=p.updated_at,
        )


class PolicyPage(BaseModel):
    items: list[Policy]
    page: int
    size: int
    total: int
