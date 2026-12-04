"""Store validating receipt recipient evidence.

Revision ID: 0041
Revises: 0040
"""

import sqlalchemy as sa
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messaging_receipts",
        sa.Column("recipient_address", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("messaging_receipts", "recipient_address")
