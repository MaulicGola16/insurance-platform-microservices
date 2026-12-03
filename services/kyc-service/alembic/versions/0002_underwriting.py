"""Underwriting applications (ADR-0011): a human review when cover is above the automatic eligibility limits.

Revision ID: 0002_underwriting
Revises: 0001_kyc_tables
"""

import sqlalchemy as sa

from alembic import op

revision = "0002_underwriting"
down_revision = "0001_kyc_tables"


def upgrade():
    op.create_table(
        "underwriting_application",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("quote_id", sa.Uuid(), nullable=False),
        sa.Column("product_type", sa.String(10), nullable=False),
        sa.Column("sum_insured", sa.BigInteger(), nullable=False),
        sa.Column("age", sa.Integer(), nullable=True),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("risk_summary", sa.JSON(), nullable=False),
        sa.Column("customer_note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('PENDING','APPROVED','DECLINED')", name="ck_underwriting_status"),
    )
    op.create_index("ix_underwriting_customer_quote", "underwriting_application", ["customer_id", "quote_id"])
    op.create_index("ix_underwriting_status_created", "underwriting_application", ["status", "created_at"])


def downgrade():
    op.drop_table("underwriting_application")
