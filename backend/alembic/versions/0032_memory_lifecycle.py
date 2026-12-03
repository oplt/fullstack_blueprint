"""Add durable memory purge state and bounded lifecycle lookup indexes.

Revision ID: 0032
Revises: 0031
"""

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("memory_registry", sa.Column("purge_after", sa.DateTime(timezone=True)))
    op.add_column(
        "memory_registry",
        sa.Column("purge_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_check_constraint(
        "ck_memory_registry_purge_attempts", "memory_registry", "purge_attempts >= 0"
    )
    op.create_index(
        "ix_memory_registry_expiry_due",
        "memory_registry",
        ["expires_at", "id"],
        postgresql_where=sa.text(
            "status IN ('active', 'pending_confirmation', 'corrected', 'superseded')"
        ),
    )
    op.create_index(
        "ix_memory_registry_review_due",
        "memory_registry",
        ["review_expires_at", "id"],
        postgresql_where=sa.text("status = 'pending_confirmation'"),
    )
    op.create_index(
        "ix_memory_registry_purge_due",
        "memory_registry",
        ["purge_after", "id"],
        postgresql_where=sa.text("status = 'delete_pending'"),
    )
    op.create_index(
        "ix_memory_registry_supersedes_external_id",
        "memory_registry",
        ["supersedes_external_id"],
    )


def downgrade():
    connection = op.get_bind()
    pending = connection.execute(
        sa.text("SELECT 1 FROM memory_registry WHERE status = 'delete_pending' LIMIT 1")
    ).first()
    if pending:
        raise RuntimeError("Resolve pending memory purges before downgrade")
    op.drop_index("ix_memory_registry_supersedes_external_id", table_name="memory_registry")
    op.drop_index("ix_memory_registry_purge_due", table_name="memory_registry")
    op.drop_index("ix_memory_registry_review_due", table_name="memory_registry")
    op.drop_index("ix_memory_registry_expiry_due", table_name="memory_registry")
    op.drop_constraint("ck_memory_registry_purge_attempts", "memory_registry", type_="check")
    op.drop_column("memory_registry", "purge_attempts")
    op.drop_column("memory_registry", "purge_after")
