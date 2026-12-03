"""Constrain memory version links to a single non-self successor.

Revision ID: 0035
Revises: 0034
"""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    op.create_check_constraint(
        "ck_memory_registry_version_positive", "memory_registry", "version >= 1"
    )
    op.create_check_constraint(
        "ck_memory_registry_no_self_version",
        "memory_registry",
        "supersedes_external_id IS NULL OR supersedes_external_id <> external_memory_id",
    )
    op.create_unique_constraint(
        "uq_memory_registry_predecessor", "memory_registry", ["supersedes_external_id"]
    )


def downgrade():
    op.drop_constraint("uq_memory_registry_predecessor", "memory_registry", type_="unique")
    op.drop_constraint("ck_memory_registry_no_self_version", "memory_registry", type_="check")
    op.drop_constraint("ck_memory_registry_version_positive", "memory_registry", type_="check")
