"""0030 adds review staging without rewriting existing memories."""

import importlib
import os

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.mark.asyncio
async def test_review_migration_upgrade_and_downgrade(monkeypatch):
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    migration = importlib.import_module("backend.alembic.versions.0030_memory_review_staging")
    try:
        async with engine.begin() as connection:
            await connection.execute(
                sa.text("""CREATE TABLE memory_registry (
                id VARCHAR PRIMARY KEY, user_id VARCHAR, created_at TIMESTAMPTZ,
                status VARCHAR, provenance_json TEXT)""")
            )
            await connection.execute(
                sa.text("""INSERT INTO memory_registry
                VALUES ('r', 'u', now(), 'pending_confirmation', '{"source":"chat"}')""")
            )

            def roundtrip(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.upgrade()
                row = (
                    sync_connection.execute(sa.text("SELECT * FROM memory_registry"))
                    .mappings()
                    .one()
                )
                assert row["proposal_content"] is None and row["review_expires_at"] is None
                assert row["approved_from_version"] is None
                assert row["status"] == "pending_confirmation"
                assert row["provenance_json"] == '{"source":"chat"}'
                assert "ix_memory_registry_management" in {
                    index["name"]
                    for index in sa.inspect(sync_connection).get_indexes("memory_registry")
                }
                migration.downgrade()
                assert "proposal_content" not in {
                    column["name"]
                    for column in sa.inspect(sync_connection).get_columns("memory_registry")
                }
                assert sync_connection.scalar(sa.text("SELECT count(*) FROM memory_registry")) == 1

            await connection.run_sync(roundtrip)
            await connection.execute(sa.text("DROP TABLE memory_registry"))
    finally:
        await engine.dispose()
