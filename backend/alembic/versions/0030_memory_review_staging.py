"""Local proposal staging and idempotent approval references.

Revision ID: 0030
Revises: 0029
"""

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("memory_registry", sa.Column("proposal_content", sa.Text()))
    op.add_column("memory_registry", sa.Column("approved_from_version", sa.Integer()))
    op.add_column("memory_registry", sa.Column("review_expires_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_memory_registry_management", "memory_registry", ["user_id", "created_at", "id"]
    )


def downgrade():
    op.drop_index("ix_memory_registry_management", table_name="memory_registry")
    op.drop_column("memory_registry", "approved_from_version")
    op.drop_column("memory_registry", "review_expires_at")
    op.drop_column("memory_registry", "proposal_content")
