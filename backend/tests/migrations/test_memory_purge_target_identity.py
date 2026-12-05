"""Provider-scoped purge work survives migration and duplicate remote IDs."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
@pytest.mark.parametrize("migrated_db", ["0050"], indirect=True)
async def test_0051_preserves_targets_and_scopes_uniqueness(migrated_db):
    config, db = migrated_db
    await db.execute(
        text(
            "INSERT INTO memory_provider_purge_targets "
            "(external_memory_id, provider_instance_id, purge_after, purge_attempts, created_at) "
            "VALUES ('same-id', 'provider-a', now(), 0, now())"
        )
    )
    await db.commit()

    await asyncio.to_thread(command.upgrade, config, "0051")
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

    with pytest.raises(RuntimeError, match="duplicate remote IDs"):
        await asyncio.to_thread(command.downgrade, config, "0050")
    await db.rollback()
    await db.execute(
        text("DELETE FROM memory_provider_purge_targets WHERE provider_instance_id = 'provider-b'")
    )
    await db.commit()
    await asyncio.to_thread(command.downgrade, config, "0050")
    assert (
        await db.scalar(
            text(
                "SELECT provider_instance_id FROM memory_provider_purge_targets "
                "WHERE external_memory_id = 'same-id'"
            )
        )
        == "provider-a"
    )
