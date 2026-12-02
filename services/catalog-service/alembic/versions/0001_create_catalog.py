"""create products and plans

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
        "products",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("type IN ('HEALTH','MOTOR','LIFE')", name="ck_products_type"),
    )
    op.create_index("ix_products_type_active", "products", ["type", "active"])
    op.create_table(
        "plans",
        sa.Column("plan_id", sa.Uuid(), primary_key=True),
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("coverage", postgresql.JSONB(), nullable=False),
        sa.Column("exclusions", postgresql.JSONB(), nullable=False),
        sa.Column("sum_insured_options", postgresql.JSONB(), nullable=False),
        sa.Column("term_options_months", postgresql.JSONB(), nullable=False),
        sa.Column("add_ons", postgresql.JSONB(), nullable=False),
        sa.Column("premium_rule", postgresql.JSONB(), nullable=False),
    )
    op.create_index("ix_plans_product_id", "plans", ["product_id"])


def downgrade() -> None:
    op.drop_index("ix_plans_product_id", table_name="plans")
    op.drop_table("plans")
    op.drop_index("ix_products_type_active", table_name="products")
    op.drop_table("products")
