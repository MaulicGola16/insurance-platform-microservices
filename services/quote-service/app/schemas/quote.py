"""Pydantic models mirroring specs/contracts/openapi/quote.yaml (T-07). Requests forbid unknown fields."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Money = Annotated[int, Field(ge=0, le=2**53 - 1)]
QuoteStatus = Literal["ACTIVE", "SAVED", "USED", "EXPIRED"]


class _Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    planId: UUID
    sumInsured: Annotated[int, Field(gt=0, le=2**53 - 1)]
    termMonths: Literal[12, 24, 36]
    age: Annotated[int, Field(ge=0, le=100)] | None = None
    vehicleAgeYears: Annotated[int, Field(ge=0, le=30)] | None = None
    addOns: Annotated[list[Annotated[str, Field(min_length=1, max_length=60)]], Field(max_length=20)] = []
    customerId: UUID | None = None


class PremiumBreakdown(_Camel):
    basePremium: Money
    riskFactor: float
    sumInsuredFactor: float
    addOnsTotal: Money
    termMultiplier: float
    subtotal: Money
    taxRate: float
    tax: Money
    total: Money


class Quote(_Camel):
    id: UUID
    customerId: UUID | None = None
    createdByAgentId: UUID | None = None
    productId: str
    productType: Literal["HEALTH", "MOTOR", "LIFE"]
    planId: UUID
    planName: str
    premiumRuleVersion: int
    inputs: dict[str, object]
    breakdown: PremiumBreakdown
    totalPremium: Money
    currency: str = "INR"
    status: QuoteStatus
    expiresAt: datetime
    createdAt: datetime


class QuoteList(BaseModel):
    items: list[Quote]


class CompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quoteIds: Annotated[list[UUID], Field(min_length=2, max_length=3)]


class CompareResponse(BaseModel):
    quotes: list[Quote]
    cheapestQuoteId: UUID
    highestSumInsuredQuoteId: UUID


class ConsumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customerId: UUID
