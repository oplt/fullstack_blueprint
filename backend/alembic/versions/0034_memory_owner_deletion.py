"""Cascade owner deletion and retain remote provider purge targets.

Revision ID: 0034
Revises: 0033
"""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("memory_registry", sa.Column("provider_instance_id", sa.String(64)))
    op.create_table(
        "memory_provider_purge_targets",
        sa.Column("external_memory_id", sa.String(128), primary_key=True),
        sa.Column("provider_instance_id", sa.String(64)),
        sa.Column("purge_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("purge_attempts", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("purge_attempts >= 0", name="ck_memory_provider_purge_attempts"),
    )
    op.create_index(
        "ix_memory_provider_purge_due",
        "memory_provider_purge_targets",
        ["purge_after", "external_memory_id"],
    )
    op.execute(
        """
        CREATE FUNCTION queue_memory_provider_purge() RETURNS trigger AS $$
        BEGIN
            IF OLD.status <> 'deleted'
               AND OLD.external_memory_id NOT LIKE 'native:%'
               AND OLD.external_memory_id NOT LIKE 'proposal:%' THEN
                INSERT INTO memory_provider_purge_targets
                    (external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at)
                VALUES (OLD.external_memory_id, OLD.provider_instance_id, now(), 0, now())
                ON CONFLICT (external_memory_id) DO NOTHING;
            END IF;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER memory_registry_provider_purge
        BEFORE DELETE ON memory_registry FOR EACH ROW
        EXECUTE FUNCTION queue_memory_provider_purge()
        """
    )
    for table in ("memory_registry", "memory_audit_logs"):
        op.drop_constraint(f"{table}_user_id_fkey", table, type_="foreignkey")
        op.create_foreign_key(
            f"{table}_user_id_fkey", table, "users", ["user_id"], ["id"], ondelete="CASCADE"
        )


def downgrade():
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM memory_provider_purge_targets LIMIT 1")).first():
        raise RuntimeError("Resolve remote memory purges before downgrade")
    if connection.execute(
        sa.text("SELECT 1 FROM memory_registry WHERE provider_instance_id IS NOT NULL LIMIT 1")
    ).first():
        raise RuntimeError("Export provider identities before downgrade")
    for table in ("memory_registry", "memory_audit_logs"):
        op.drop_constraint(f"{table}_user_id_fkey", table, type_="foreignkey")
        op.create_foreign_key(
            f"{table}_user_id_fkey", table, "users", ["user_id"], ["id"], ondelete="SET NULL"
        )
    op.execute("DROP TRIGGER memory_registry_provider_purge ON memory_registry")
    op.execute("DROP FUNCTION queue_memory_provider_purge()")
    op.drop_index("ix_memory_provider_purge_due", table_name="memory_provider_purge_targets")
    op.drop_table("memory_provider_purge_targets")
    op.drop_column("memory_registry", "provider_instance_id")
