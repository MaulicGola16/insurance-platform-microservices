"""SQLAlchemy models for PostgreSQL `agent_db`."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TASK_TYPES = ("CANCEL_POLICY", "CLAIM_DISPUTE", "REFUND_REQUEST", "UPDATE_DETAILS", "HUMAN_CALLBACK", "OTHER")
TASK_STATUSES = ("OPEN", "APPROVED", "REJECTED", "DONE")


def _in(values: tuple[str, ...]) -> str:
    return ",".join(f"'{v}'" for v in values)


class Base(DeclarativeBase):
    pass


class ConversationRow(Base):
    __tablename__ = "conversation"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_conversation_user_updated", "user_id", "updated_at"),)


class MessageRow(Base):
    __tablename__ = "message"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    tools_used: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint("role IN ('user','assistant')", name="ck_message_role"),
        Index("ix_message_conversation_created", "conversation_id", "created_at"),
    )


class AgentTaskRow(Base):
    __tablename__ = "agent_task"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(f"type IN ({_in(TASK_TYPES)})", name="ck_agent_task_type"),
        CheckConstraint(f"status IN ({_in(TASK_STATUSES)})", name="ck_agent_task_status"),
        Index("ix_agent_task_customer", "customer_id"),
        Index("ix_agent_task_agent_status", "assigned_agent_id", "status"),
    )


class AgentAuditRow(Base):
    __tablename__ = "agent_audit"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    user_message_masked: Mapped[str] = mapped_column(Text, nullable=False)
    reply: Mapped[str] = mapped_column(Text, nullable=False)
    tools: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    agents: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)  # ADR-0013
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_agent_audit_user_created", "user_id", "created_at"),)


# ----------------------------------------------------------------------------------- memory (ADR-0014)

FACT_KEYS = (
    "preferred_name",
    "contact_channel",
    "contact_time",
    "language",
    "family",
    "city",
    "answer_style",
    "note",
)


class WorkingMemoryRow(Base):
    """Short-term memory of one conversation (BR-19): focus, last list, awaiting slot, pending action."""

    __tablename__ = "working_memory"

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    slots: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_working_memory_user", "user_id"),)


class MemoryEpisodeRow(Base):
    """Long-term episodic memory: one summary per conversation (BR-21)."""

    __tablename__ = "memory_episode"

    conversation_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    events: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_memory_episode_user_updated", "user_id", "updated_at"),)


class MemoryFactRow(Base):
    """Semantic memory: facts the user stated about themselves (BR-22)."""

    __tablename__ = "memory_fact"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        CheckConstraint(f"key IN ({_in(FACT_KEYS)})", name="ck_memory_fact_key"),
        CheckConstraint("source IN ('STATED','EXPLICIT')", name="ck_memory_fact_source"),
        CheckConstraint("char_length(value) <= 120", name="ck_memory_fact_value_len"),
        Index("ix_memory_fact_user_key", "user_id", "key"),
    )
