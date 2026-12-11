"""Provider-scoped purge work survives migration and duplicate remote IDs."""

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
async def test_baseline_preserves_provider_scoped_purge_targets(migrated_db):
    config, db = migrated_db
    await db.execute(
        text(
            "INSERT INTO memory_provider_purge_targets "
            "(external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at) "
            "VALUES ('same-id', 'provider-a', now(), 0, now())"
        )
    )
    await db.commit()

    await asyncio.to_thread(command.upgrade, config, "head")
    await db.execute(
        text(
            "INSERT INTO memory_provider_purge_targets "
            "(external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at) "
            "VALUES ('same-id', 'provider-b', now(), 0, now())"
        )
    )
    await db.commit()
    rows = (
        await db.execute(
            text(
                "SELECT id, provider_instance_id FROM memory_provider_purge_targets "
                "WHERE external_memory_id = 'same-id' ORDER BY provider_instance_id"
            )
        )
    ).all()
    assert len(rows) == 2
    assert rows[0].id != rows[1].id
    assert [row.provider_instance_id for row in rows] == ["provider-a", "provider-b"]

    with pytest.raises(IntegrityError):
        await db.execute(
            text(
                "INSERT INTO memory_provider_purge_targets "
                "(external_memory_id, provider_instance_id, purge_after, "
                "purge_attempts, created_at) "
                "VALUES ('same-id', 'provider-a', now(), 0, now())"
            )
        )
    await db.rollback()
