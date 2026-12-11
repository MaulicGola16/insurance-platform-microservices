"""Agent memory (ADR-0014): working_memory, memory_episode, memory_fact.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

FACT_KEYS = "'preferred_name','contact_channel','contact_time','language','family','city','answer_style','note'"


def upgrade() -> None:
    op.create_table(
        "working_memory",
        sa.Column("conversation_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("slots", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_working_memory_user", "working_memory", ["user_id"])

    op.create_table(
        "memory_episode",
        sa.Column("conversation_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("events", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_memory_episode_user_updated", "memory_episode", ["user_id", "updated_at"])

    op.create_table(
        "memory_fact",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(f"key IN ({FACT_KEYS})", name="ck_memory_fact_key"),
        sa.CheckConstraint("source IN ('STATED','EXPLICIT')", name="ck_memory_fact_source"),
        sa.CheckConstraint("char_length(value) <= 120", name="ck_memory_fact_value_len"),
    )
    op.create_index("ix_memory_fact_user_key", "memory_fact", ["user_id", "key"])


def downgrade() -> None:
    op.drop_table("memory_fact")
    op.drop_table("memory_episode")
    op.drop_table("working_memory")
