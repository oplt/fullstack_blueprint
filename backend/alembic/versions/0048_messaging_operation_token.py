"""Add a unique webhook operation fence token.

Revision ID: 0048
Revises: 0047
"""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messaging_installations",
        sa.Column("operation_token", sa.String(length=36), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("messaging_installations", "operation_token")
