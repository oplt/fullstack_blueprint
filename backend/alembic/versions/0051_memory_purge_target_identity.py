"""Keep purge targets for identical remote IDs at different provider instances.

Revision ID: 0051
Revises: 0050
"""

import sqlalchemy as sa
from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "memory_provider_purge_targets",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
    )
    op.drop_constraint(
        "memory_provider_purge_targets_pkey", "memory_provider_purge_targets", type_="primary"
    )
    op.create_primary_key(
        "memory_provider_purge_targets_pkey", "memory_provider_purge_targets", ["id"]
    )
    op.create_unique_constraint(
        "uq_memory_purge_destination",
        "memory_provider_purge_targets",
        ["external_memory_id", "provider_instance_id"],
        postgresql_nulls_not_distinct=True,
    )
    # The existing triggers must use the new destination key. An unqualified
    # conflict handler also protects every unique constraint on this table.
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


def downgrade() -> None:
    connection = op.get_bind()
    duplicate = connection.execute(
        sa.text(
            "SELECT 1 FROM memory_provider_purge_targets "
            "GROUP BY external_memory_id HAVING count(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicate:
        raise RuntimeError("Resolve duplicate remote IDs across providers before downgrade")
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
                ON CONFLICT (external_memory_id) DO NOTHING;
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
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION queue_native_import_origin_purge() RETURNS trigger AS $$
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
    op.drop_constraint(
        "uq_memory_purge_destination", "memory_provider_purge_targets", type_="unique"
    )
    op.drop_constraint(
        "memory_provider_purge_targets_pkey", "memory_provider_purge_targets", type_="primary"
    )
    op.drop_column("memory_provider_purge_targets", "id")
    op.create_primary_key(
        "memory_provider_purge_targets_pkey",
        "memory_provider_purge_targets",
        ["external_memory_id"],
    )
