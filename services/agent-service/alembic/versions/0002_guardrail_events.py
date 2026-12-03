"""Guardrail event log (ADR-0009): blocked prompts, flagged content, AI record access, output validation.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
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
