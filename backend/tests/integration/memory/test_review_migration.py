"""The current migrated schema supports review staging and its management index."""

import pytest
import sqlalchemy as sa
from backend.modules.memory.models import MemoryRegistry


@pytest.mark.asyncio
async def test_review_schema_defaults_and_management_index(migrated_db):
    _, db = migrated_db
    row = MemoryRegistry(
        external_memory_id="review",
        memory_level="user",
        status="pending_confirmation",
        provenance_json='{"source":"chat"}',
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    assert row.proposal_content is None and row.review_expires_at is None
    assert row.approved_from_version is None
    assert row.status == "pending_confirmation"
    assert row.provenance_json == '{"source":"chat"}'
    indexes = await (await db.connection()).run_sync(
        lambda connection: sa.inspect(connection).get_indexes("memory_registry")
    )
    assert "ix_memory_registry_management" in {index["name"] for index in indexes}
