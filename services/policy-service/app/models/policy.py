"""SQLAlchemy models for `policy_db` (schema created by Alembic migration 0001)."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Date, DateTime, Integer, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class PolicyRow(Base):
    __tablename__ = "policies"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    policy_number: Mapped[str | None] = mapped_column(String(32), unique=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    quote_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True)
    product_type: Mapped[str] = mapped_column(String(10))
    product_id: Mapped[str] = mapped_column(String(64))
    plan_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    plan_name: Mapped[str] = mapped_column(String(200))
    sum_insured: Mapped[int] = mapped_column(BigInteger)
    premium_amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    term_months: Mapped[int] = mapped_column(Integer)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))
    previous_policy_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    nominee_name: Mapped[str | None] = mapped_column(String(200))
    nominee_relationship: Mapped[str | None] = mapped_column(String(100))
    failed_payment_count: Mapped[int] = mapped_column(Integer, default=0)
    payment_due_by: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    document_path: Mapped[str | None] = mapped_column(String(300))
    cancellation_reason: Mapped[str | None] = mapped_column(String(500))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OutboxEventRow(Base):
    __tablename__ = "outbox_event"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    event_type: Mapped[str] = mapped_column(String(64))
    routing_key: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProcessedEventRow(Base):
    __tablename__ = "processed_event"

    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RenewalReminderRow(Base):
    __tablename__ = "renewal_reminder"

    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    days_before: Mapped[int] = mapped_column(Integer, primary_key=True)
    sent_on: Mapped[date] = mapped_column(Date)


class PolicyRefundRow(Base):
    __tablename__ = "policy_refund"

    refund_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    policy_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    amount: Mapped[int] = mapped_column(BigInteger)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
