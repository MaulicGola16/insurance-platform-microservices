"""KYC profile, documents, verification checks and the guardrail event log (ADR-0008, ADR-0009).

Revision ID: 0001_kyc_tables
Revises:
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001_kyc_tables"
down_revision = None


def upgrade():
    op.create_table(
        "kyc_profile",
        sa.Column("customer_id", sa.Uuid(), primary_key=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("full_name", sa.String(100)),
        sa.Column("date_of_birth", sa.Date()),
        sa.Column("id_type", sa.String(20)),
        sa.Column("id_number_hash", sa.String(64)),
        sa.Column("id_last4", sa.String(4)),
        sa.Column("annual_income", sa.BigInteger()),
        sa.Column("income_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("review_note", sa.Text()),
        sa.Column("reviewed_by", sa.Uuid()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True)),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('NOT_STARTED','IN_PROGRESS','SUBMITTED','AWAITING_REVIEW','VERIFIED','REJECTED',"
            "'RESUBMIT_REQUIRED')", name="ck_kyc_profile_status",
        ),
    )
    op.create_index("ix_kyc_profile_status_updated", "kyc_profile", ["status", "updated_at"])
    op.create_table(
        "kyc_document",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("kyc_profile.customer_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("doc_type", sa.String(20), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(100), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(500), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_kyc_document_customer", "kyc_document", ["customer_id"])
    op.create_table(
        "kyc_check",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), sa.ForeignKey("kyc_profile.customer_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("recommendation", sa.String(16)),
        sa.Column("confidence", sa.Integer()),
        sa.Column("summary", sa.Text()),
        sa.Column("details", sa.JSON()),
        sa.Column("document_ids", sa.JSON(), nullable=False),
        sa.Column("model", sa.String(100)),
        sa.Column("error", sa.String(40)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_kyc_check_customer_created", "kyc_check", ["customer_id", "created_at"])
    create_guardrail_event_table()


def create_guardrail_event_table():
    op.create_table(
        "guardrail_event",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text()),
        sa.Column("actor_role", sa.Text()),
        sa.Column("resource_type", sa.Text()),
        sa.Column("resource_id", sa.Text()),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_guardrail_event_created", "guardrail_event", ["created_at"])
    op.create_index("ix_guardrail_event_kind_created", "guardrail_event", ["kind", "created_at"])


def downgrade():
    op.drop_table("guardrail_event")
    op.drop_table("kyc_check")
    op.drop_table("kyc_document")
    op.drop_table("kyc_profile")
