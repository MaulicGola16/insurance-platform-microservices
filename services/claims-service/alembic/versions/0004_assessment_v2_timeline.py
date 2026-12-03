"""AI assessment v2 (confidence band) and the claim timeline (status changes + notes the customer sees).

Revision ID: 0004_assessment_v2_timeline
Revises: 0003_guardrail_events
"""

import sqlalchemy as sa

from alembic import op

revision = "0004_assessment_v2_timeline"
down_revision = "0003_guardrail_events"


def upgrade():
    op.add_column("claim_assessments", sa.Column("confidence_band", sa.String(8), nullable=True))
    op.alter_column("claim_assessments", "recommendation", type_=sa.String(24), existing_nullable=True)
    op.create_table(
        "claim_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("claim_id", sa.Uuid(), sa.ForeignKey("claims.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("status", sa.String(20), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("visible_to_customer", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("actor_role", sa.String(16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_claim_events_claim_created", "claim_events", ["claim_id", "created_at"])


def downgrade():
    op.drop_table("claim_events")
    op.drop_column("claim_assessments", "confidence_band")
