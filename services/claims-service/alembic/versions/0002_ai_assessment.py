"""AI claim assessment (ADR-0007): document types, claim product type, claim_assessments.

Revision ID: 0002_ai_assessment
Revises: 0001_claim_tables
"""

import sqlalchemy as sa

from alembic import op

revision = "0002_ai_assessment"
down_revision = "0001_claim_tables"


def upgrade():
    op.add_column("claims", sa.Column("product_type", sa.String(16), nullable=True))
    op.add_column(
        "claim_documents", sa.Column("doc_type", sa.String(32), nullable=False, server_default="OTHER")
    )
    op.create_table(
        "claim_assessments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("claim_id", sa.Uuid(), sa.ForeignKey("claims.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("recommendation", sa.String(20), nullable=True),
        sa.Column("confidence", sa.Integer(), nullable=True),
        sa.Column("suggested_amount", sa.BigInteger(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("document_ids", sa.JSON(), nullable=False),
        sa.Column("model", sa.String(100), nullable=True),
        sa.Column("error", sa.String(200), nullable=True),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_decision", sa.String(16), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_claim_assessments_claim_id", "claim_assessments", ["claim_id"])


def downgrade():
    op.drop_table("claim_assessments")
    op.drop_column("claim_documents", "doc_type")
    op.drop_column("claims", "product_type")
