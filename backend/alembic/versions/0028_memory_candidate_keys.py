"""Add scoped lexical/identity candidate lookup without copying memory content.

Revision ID: 0028
Revises: 0027
"""

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "memory_candidate_keys",
        sa.Column("registry_id", sa.String(), nullable=False),
        sa.Column("lookup_key", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(["registry_id"], ["memory_registry.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("registry_id", "lookup_key"),
    )
    op.create_index(
        "ix_memory_candidate_keys_lookup",
        "memory_candidate_keys",
        ["lookup_key", "registry_id"],
    )


def downgrade():
    op.drop_index("ix_memory_candidate_keys_lookup", table_name="memory_candidate_keys")
    op.drop_table("memory_candidate_keys")
