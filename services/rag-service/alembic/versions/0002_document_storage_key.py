"""Keep the original upload in document storage: document.storage_key.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02
"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document", sa.Column("storage_key", sa.String(300), nullable=True))


def downgrade() -> None:
    op.drop_column("document", "storage_key")
