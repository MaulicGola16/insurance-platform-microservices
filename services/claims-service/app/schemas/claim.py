from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policyId: UUID
    incidentDate: date
    claimedAmount: int = Field(gt=0)
    description: str = Field(min_length=10, max_length=5000)

class DocumentView(BaseModel):
    id: UUID
    fileName: str
    contentType: Literal["application/pdf", "image/jpeg", "image/png"]
    sizeBytes: int
    uploadedAt: datetime

class ClaimView(BaseModel):
    id: UUID
    claimNumber: str
    policyId: UUID
    customerId: UUID
    incidentDate: date
    claimedAmount: int
    approvedAmount: int | None = None
    currency: str = "INR"
    description: str
    status: Literal["SUBMITTED", "UNDER_REVIEW", "APPROVED", "REJECTED", "PAID"]
    decisionReason: str | None = None
    documents: list[DocumentView] = []
    createdAt: datetime
    updatedAt: datetime

class StatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["UNDER_REVIEW", "APPROVED", "REJECTED", "PAID"]
    approvedAmount: int | None = None
    reason: str | None = None


class NoteRequest(BaseModel):
    """Status note on the claim timeline (BR-19)."""

    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=2, max_length=1000)
    visibleToCustomer: bool = True


class AssessmentReviewRequest(BaseModel):
    """Human decision on an AI verdict (ADR-0007)."""

    model_config = ConfigDict(extra="forbid")
    decision: Literal["ACCEPT", "OVERRIDE"]
    note: str | None = Field(None, max_length=1000)
    approvedAmount: int | None = Field(None, gt=0)
