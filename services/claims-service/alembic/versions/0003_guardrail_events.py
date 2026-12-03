"""Guardrail event log (ADR-0009): blocked prompts, flagged content, AI record access, output validation.

Revision ID: 0003_guardrail_events
Revises: 0002_ai_assessment
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003_guardrail_events"
down_revision = "0002_ai_assessment"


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
