"""Persist canonical event, confirmation and ranking metadata without invented evidence.

Revision ID: 0029
Revises: 0028
"""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("memory_registry", sa.Column("occurred_at", sa.DateTime(timezone=True)))
    op.add_column("memory_registry", sa.Column("last_confirmed_at", sa.DateTime(timezone=True)))
    op.add_column(
        "memory_registry", sa.Column("importance", sa.Float(), nullable=False, server_default="0.5")
    )
    op.add_column(
        "memory_registry",
        sa.Column("entities_json", sa.Text(), nullable=False, server_default="[]"),
    )


def downgrade():
    for column in ("entities_json", "importance", "last_confirmed_at", "occurred_at"):
        op.drop_column("memory_registry", column)
