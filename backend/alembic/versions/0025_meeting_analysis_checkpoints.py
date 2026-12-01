"""Add durable model checkpoints to meeting analysis runs.

Revision ID: 0025
Revises: 0024
"""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "meeting_analysis_runs",
        sa.Column(
            "checkpoint_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json")
        ),
    )


def downgrade():
    op.drop_column("meeting_analysis_runs", "checkpoint_json")
