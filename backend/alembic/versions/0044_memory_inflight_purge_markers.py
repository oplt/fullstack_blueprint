"""Preserve in-flight memory operation markers during owner deletion.

The original owner-deletion trigger skipped proposal rows entirely. A review
approval copies its stable operation ID into provenance before remote I/O, so a
proposal deleted mid-approval must retain that marker for operator
reconciliation even though no provider ID was adopted yet.
"""

from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None


_ORIGINAL_FUNCTION = """
CREATE OR REPLACE FUNCTION queue_memory_provider_purge() RETURNS trigger AS $$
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

_UPDATED_FUNCTION = """
CREATE OR REPLACE FUNCTION queue_memory_provider_purge() RETURNS trigger AS $$
DECLARE
    operation_id text;
BEGIN
    IF OLD.status = 'deleted' OR OLD.external_memory_id LIKE 'native:%' THEN
        RETURN OLD;
    END IF;
    IF OLD.external_memory_id LIKE 'proposal:%' THEN
        BEGIN
            operation_id := (OLD.provenance_json::jsonb ->> 'operation_id');
        EXCEPTION WHEN others THEN
            operation_id := NULL;
        END;
        IF operation_id IS NOT NULL THEN
            INSERT INTO memory_provider_purge_targets
                (external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at)
            VALUES ('operation:' || operation_id, OLD.provider_instance_id, now(), 0, now())
            ON CONFLICT (external_memory_id) DO NOTHING;
        END IF;
        RETURN OLD;
    END IF;
    INSERT INTO memory_provider_purge_targets
        (external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at)
    VALUES (OLD.external_memory_id, OLD.provider_instance_id, now(), 0, now())
    ON CONFLICT (external_memory_id) DO NOTHING;
    RETURN OLD;
END;
$$ LANGUAGE plpgsql
"""


def upgrade() -> None:
    op.execute(_UPDATED_FUNCTION)


def downgrade() -> None:
    op.execute(_ORIGINAL_FUNCTION)
