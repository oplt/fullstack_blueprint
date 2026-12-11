"""Restore remote deletion triggers omitted when the schema was squashed."""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION queue_memory_provider_purge() RETURNS trigger AS $$
        DECLARE operation_id text;
        BEGIN
            IF OLD.status = 'deleted' OR OLD.external_memory_id LIKE 'native:%' THEN
                RETURN OLD;
            END IF;
            IF OLD.external_memory_id LIKE 'proposal:%' THEN
                BEGIN
                    operation_id := OLD.provenance_json::jsonb ->> 'operation_id';
                EXCEPTION WHEN others THEN
                    operation_id := NULL;
                END;
                IF operation_id IS NULL THEN
                    RETURN OLD;
                END IF;
                INSERT INTO memory_provider_purge_targets
                    (external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at)
                VALUES ('operation:' || operation_id, OLD.provider_instance_id, now(), 0, now())
                ON CONFLICT DO NOTHING;
                RETURN OLD;
            END IF;
            INSERT INTO memory_provider_purge_targets
                (external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at)
            VALUES (OLD.external_memory_id, OLD.provider_instance_id, now(), 0, now())
            ON CONFLICT DO NOTHING;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION queue_native_import_origin_purge() RETURNS trigger AS $$
        BEGIN
            IF OLD.purge_on_delete THEN
                INSERT INTO memory_provider_purge_targets
                    (external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at)
                VALUES (OLD.original_external_id, OLD.original_provider_id, now(), 0, now())
                ON CONFLICT DO NOTHING;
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
    op.execute("DROP TRIGGER memory_registry_provider_purge ON memory_registry")
    op.execute("DROP FUNCTION queue_memory_provider_purge()")
