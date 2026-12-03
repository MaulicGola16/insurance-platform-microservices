"""Customer postal address (registration + editable profile).

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"

COLUMNS = (("address_line1", 120), ("address_line2", 120), ("city", 60), ("state", 60), ("pincode", 6))


def upgrade() -> None:
    for name, size in COLUMNS:
        op.add_column("users", sa.Column(name, sa.String(size), nullable=True))


def downgrade() -> None:
    for name, _ in COLUMNS:
        op.drop_column("users", name)
