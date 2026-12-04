"""Track webhook operations and observation generations.

Revision ID: 0040
Revises: 0039
"""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "messaging_installations",
        sa.Column("webhook_observed_generation", sa.Integer(), nullable=True),
    )
    op.add_column(
        "messaging_installations", sa.Column("operation_kind", sa.String(length=32), nullable=True)
    )
    op.add_column(
        "messaging_installations",
        sa.Column("operation_status", sa.String(length=24), nullable=True),
    )
    op.add_column(
        "messaging_installations",
        sa.Column("operation_generation", sa.Integer(), nullable=True),
    )
    op.add_column(
        "messaging_installations",
        sa.Column("operation_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "messaging_installations",
        sa.Column("operation_error", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("messaging_installations", "operation_error")
    op.drop_column("messaging_installations", "operation_started_at")
    op.drop_column("messaging_installations", "operation_generation")
    op.drop_column("messaging_installations", "operation_status")
    op.drop_column("messaging_installations", "operation_kind")
    op.drop_column("messaging_installations", "webhook_observed_generation")
