"""Create document, chunk (pgvector) and rag_audit tables.

Revision ID: 0001
Revises:
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Needs superuser or a pre-created extension (infra creates it in rag_db before migrations run).
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "document",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("doc_type", sa.String(32), nullable=False),
        sa.Column("audience", sa.String(16), nullable=False),
        sa.Column("product_type", sa.String(16)),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True)),
        sa.Column("source_filename", sa.String(255)),
        sa.Column("chunk_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("embedding_model", sa.String(100), nullable=False),
        sa.Column("created_by", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "doc_type IN ('POLICY_WORDING','TERMS','CLAIM_GUIDE','SOP','FAQ')", name="ck_document_doc_type"
        ),
        sa.CheckConstraint("audience IN ('PUBLIC','STAFF')", name="ck_document_audience"),
        sa.CheckConstraint(
            "product_type IS NULL OR product_type IN ('HEALTH','MOTOR','LIFE')", name="ck_document_product"
        ),
    )
    op.create_index("ix_document_title", "document", ["title"])
    op.create_index("ix_document_created_at", "document", ["created_at"])
    op.create_table(
        "chunk",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "document_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("document.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("audience", sa.String(16), nullable=False),
        sa.Column("product_type", sa.String(16)),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True)),
        sa.Column("embedding", Vector(1536), nullable=False),
        sa.Column("embedding_model", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_chunk_document_ordinal"),
    )
    op.create_index("ix_chunk_document_id", "chunk", ["document_id"])
    op.create_index("ix_chunk_embedding_model", "chunk", ["embedding_model"])
    op.execute("CREATE INDEX ix_chunk_embedding_hnsw ON chunk USING hnsw (embedding vector_cosine_ops)")
    op.create_table(
        "rag_audit",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("question_masked", sa.Text, nullable=False),
        sa.Column("answer", sa.Text, nullable=False),
        sa.Column("sources", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("flagged", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_rag_audit_created_at", "rag_audit", ["created_at"])


def downgrade() -> None:
    op.drop_table("rag_audit")
    op.drop_table("chunk")
    op.drop_table("document")
