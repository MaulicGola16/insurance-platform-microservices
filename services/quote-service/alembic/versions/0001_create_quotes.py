"""create quotes table (T-05)

Revision ID: 0001
Revises:
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "quotes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("created_by_agent_id", sa.Uuid(), nullable=True),
        sa.Column("product_id", sa.Text(), nullable=False),
        sa.Column("product_type", sa.Text(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("plan_name", sa.Text(), nullable=False),
        sa.Column("premium_rule_version", sa.Integer(), nullable=False),
        sa.Column("inputs", postgresql.JSONB(), nullable=False),
        sa.Column("breakdown", postgresql.JSONB(), nullable=False),
        sa.Column("total_premium", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False, server_default="INR"),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("product_type IN ('HEALTH','MOTOR','LIFE')", name="ck_quotes_product_type"),
        sa.CheckConstraint("status IN ('SAVED','USED','EXPIRED')", name="ck_quotes_status"),
        sa.CheckConstraint("total_premium > 0", name="ck_quotes_total_positive"),
    )
    op.create_index("ix_quotes_customer_status", "quotes", ["customer_id", "status"])
    op.create_index(
        "ix_quotes_saved_expiry", "quotes", ["expires_at"], postgresql_where=sa.text("status = 'SAVED'")
    )


def downgrade() -> None:
    op.drop_index("ix_quotes_saved_expiry", table_name="quotes")
    op.drop_index("ix_quotes_customer_status", table_name="quotes")
    op.drop_table("quotes")
