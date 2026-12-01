"""Bind meeting action proposals to the analyzed transcript revision.

Revision ID: 0026
Revises: 0025
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "meeting_action_proposals",
        sa.Column("transcript_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_column("meeting_action_proposals", "transcript_version")
