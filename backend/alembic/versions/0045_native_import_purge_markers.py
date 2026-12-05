"""Preserve original provider purge work when import mappings disappear.

`native_memory_imports` is a reversible checkpoint: normal account deletion
cascades it, but the original Mem0 copy must still be purged unless an explicit
rollback is restoring that copy. A delete trigger records the original provider
ID, and rollback disables the trigger for its own mapping deletions.
"""

from alembic import op
import sqlalchemy as sa

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "native_memory_imports",
        sa.Column("purge_on_delete", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    # Backfill existing checkpoints, then rely on the model's client-side default.
    op.alter_column("native_memory_imports", "purge_on_delete", server_default=None)
    op.execute(
        """
        CREATE FUNCTION queue_native_import_origin_purge() RETURNS trigger AS $$
        BEGIN
            IF OLD.purge_on_delete THEN
                INSERT INTO memory_provider_purge_targets
                    (external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at)
                VALUES (OLD.original_external_id, OLD.original_provider_id, now(), 0, now())
                ON CONFLICT (external_memory_id) DO NOTHING;
            END IF;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER native_memory_import_origin_purge
        BEFORE DELETE ON native_memory_imports FOR EACH ROW
        EXECUTE FUNCTION queue_native_import_origin_purge()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER native_memory_import_origin_purge ON native_memory_imports")
    op.execute("DROP FUNCTION queue_native_import_origin_purge()")
    op.drop_column("native_memory_imports", "purge_on_delete")
