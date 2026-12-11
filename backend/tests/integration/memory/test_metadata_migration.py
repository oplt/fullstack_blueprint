"""Canonical metadata defaults and independent durable quarantine on current schema."""

import pytest
from backend.core.db import session as session_module
from backend.modules.memory.models import MemoryRegistry
from backend.modules.memory.repository import MemoryRegistryRepository
from sqlalchemy.ext.asyncio import async_sessionmaker


@pytest.mark.asyncio
async def test_canonical_metadata_defaults_and_quarantine(migrated_db, monkeypatch):
    _, db = migrated_db
    row = MemoryRegistry(
        external_memory_id="external",
        memory_level="user",
        status="active",
        provenance_json='{"verification":"legacy_unverified"}',
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    assert row.occurred_at is None and row.last_confirmed_at is None
    assert row.importance == 0.5 and row.entities_json == "[]"
    assert row.provenance_json == '{"verification":"legacy_unverified"}'
    monkeypatch.setattr(session_module, "SessionLocal", async_sessionmaker(db.bind))
    await MemoryRegistryRepository(None).quarantine("external")
    await db.refresh(row)
    assert row.status == "quarantined"
    assert row.conflict_status == "content_hash_mismatch"
