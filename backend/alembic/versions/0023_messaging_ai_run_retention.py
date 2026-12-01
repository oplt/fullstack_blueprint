"""Tag messaging inference runs for scoped retention.

Revision ID: 0023
Revises: 0022
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "ai_runs",
        sa.Column("origin", sa.String(length=32), nullable=False, server_default="application"),
    )
    op.create_index("ix_ai_run_origin_created", "ai_runs", ["origin", "created_at"])


def downgrade():
    op.drop_index("ix_ai_run_origin_created", table_name="ai_runs")
    op.drop_column("ai_runs", "origin")
