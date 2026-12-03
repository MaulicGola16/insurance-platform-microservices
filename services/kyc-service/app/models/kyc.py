"""SQLAlchemy models for PostgreSQL `kyc_db` (ADR-0008). ID numbers are never stored in clear."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

ID_TYPES = ("PAN", "AADHAAR", "PASSPORT", "DRIVING_LICENCE", "VOTER_ID")
DOC_TYPES = ("ID_PROOF", "INCOME_PROOF", "ADDRESS_PROOF")
STATUSES = ("NOT_STARTED", "IN_PROGRESS", "SUBMITTED", "AWAITING_REVIEW", "VERIFIED", "REJECTED", "RESUBMIT_REQUIRED")
EDITABLE = ("NOT_STARTED", "IN_PROGRESS", "RESUBMIT_REQUIRED", "REJECTED")


class Base(DeclarativeBase):
    pass


class KycProfileRow(Base):
    __tablename__ = "kyc_profile"

    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    full_name: Mapped[str | None] = mapped_column(String(100))
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    id_type: Mapped[str | None] = mapped_column(String(20))
    id_number_hash: Mapped[str | None] = mapped_column(String(64))
    id_last4: Mapped[str | None] = mapped_column(String(4))
    annual_income: Mapped[int | None] = mapped_column(BigInteger)  # paise, declared
    income_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_kyc_profile_status_updated", "status", "updated_at"),)


class KycDocumentRow(Base):
    __tablename__ = "kyc_document"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("kyc_profile.customer_id", ondelete="CASCADE"), nullable=False
    )
    doc_type: Mapped[str] = mapped_column(String(20), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_kyc_document_customer", "customer_id"),)


class KycCheckRow(Base):
    """One verification run: deterministic pattern/keyword checks + the AI read-out. Advisory only."""

    __tablename__ = "kyc_check"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("kyc_profile.customer_id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(12), nullable=False)  # PENDING | COMPLETED | FAILED
    recommendation: Mapped[str | None] = mapped_column(String(16))  # VERIFY | REJECT | NEEDS_MORE_INFO
    confidence: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    document_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    model: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_kyc_check_customer_created", "customer_id", "created_at"),)


class UnderwritingRow(Base):
    """A human review of cover above the automatic eligibility limits (ADR-0011)."""

    __tablename__ = "underwriting_application"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    quote_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    product_type: Mapped[str] = mapped_column(String(10), nullable=False)
    sum_insured: Mapped[int] = mapped_column(BigInteger, nullable=False)
    age: Mapped[int | None] = mapped_column(Integer)
    reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    risk_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    customer_note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

