"""Forward/backward metadata migration and independent durable quarantine."""

import importlib
import os

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.core.db import session as session_module
from backend.modules.memory.repository import MemoryRegistryRepository
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_canonical_metadata_migration_and_quarantine(monkeypatch):
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    migration = importlib.import_module("backend.alembic.versions.0029_memory_canonical_metadata")
    try:
        async with engine.begin() as connection:
            await connection.execute(
                sa.text("""CREATE TABLE memory_registry (
                id VARCHAR PRIMARY KEY, external_memory_id VARCHAR, status VARCHAR,
                conflict_status VARCHAR, provenance_json TEXT, updated_at TIMESTAMPTZ)""")
            )
            await connection.execute(
                sa.text("""INSERT INTO memory_registry
                (id, external_memory_id, status, conflict_status, provenance_json)
                VALUES ('r', 'external', 'active', 'unreviewed',
                        '{"verification":"legacy_unverified"}')""")
            )

            def upgrade(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.upgrade()

            await connection.run_sync(upgrade)
            row = (
                (await connection.execute(sa.text("SELECT * FROM memory_registry")))
                .mappings()
                .one()
            )
            assert row["occurred_at"] is None and row["last_confirmed_at"] is None
            assert row["importance"] == 0.5 and row["entities_json"] == "[]"
            assert row["provenance_json"] == '{"verification":"legacy_unverified"}'
        monkeypatch.setattr(session_module, "SessionLocal", async_sessionmaker(engine))
        await MemoryRegistryRepository(None).quarantine("external")
        async with engine.begin() as connection:
            row = (
                (await connection.execute(sa.text("SELECT * FROM memory_registry")))
                .mappings()
                .one()
            )
            assert row["status"] == "quarantined"
            assert row["conflict_status"] == "content_hash_mismatch"

            def downgrade(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.downgrade()
                assert "occurred_at" not in {
                    col["name"]
                    for col in sa.inspect(sync_connection).get_columns("memory_registry")
                }

            await connection.run_sync(downgrade)
            assert (
                await connection.execute(sa.text("SELECT count(*) FROM memory_registry"))
            ).scalar_one() == 1
            await connection.execute(sa.text("DROP TABLE memory_registry"))
    finally:
        await engine.dispose()
