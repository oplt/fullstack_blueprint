"""Owner deletion removes memory and retains remote provider purge work."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from alembic import command
from backend.modules.identity.models import User
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.lifecycle import MemoryLifecycle
from backend.modules.memory.models import (
    MemoryAuditLog,
    MemoryProviderPurgeTarget,
    MemoryRegistry,
    NativeMemoryContent,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker


@pytest.mark.asyncio
async def test_user_delete_cascades_versions_and_retries_remote_purge(migrated_db, monkeypatch):
    _, db = migrated_db
    user = User(email="memory-owner@example.test", password_hash="test")  # noqa: S106
    db.add(user)
    await db.flush()
    db.add_all(
        [
            MemoryRegistry(
                id="remote-version",
                external_memory_id="remote-version",
                provider_instance_id="source-instance",
                user_id=user.id,
                memory_level="user",
                status="corrected",
            ),
            MemoryRegistry(
                id="native-version",
                external_memory_id="native:native-version",
                user_id=user.id,
                memory_level="user",
                status="active",
            ),
            MemoryAuditLog(user_id=user.id, operation="add"),
        ]
    )
    await db.flush()
    db.add(NativeMemoryContent(registry_id="native-version", content="A fact"))
    await db.commit()

    await db.delete(user)
    await db.commit()
    assert (await db.scalars(select(MemoryRegistry))).all() == []
    assert (await db.scalars(select(MemoryAuditLog))).all() == []
    assert (await db.scalars(select(NativeMemoryContent))).all() == []
    targets = (await db.scalars(select(MemoryProviderPurgeTarget))).all()
    assert [row.external_memory_id for row in targets] == ["remote-version"]

    provider = AsyncMock()
    provider.instance_id = "source-instance"
    provider.delete.side_effect = [RuntimeError("outage"), None]
    monkeypatch.setattr("backend.modules.memory.lifecycle.Mem0Client", lambda _config: provider)
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    config = replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss")
    lifecycle = MemoryLifecycle(sessions, config)
    assert await lifecycle.purge_due() == 0
    target = await db.get(MemoryProviderPurgeTarget, "remote-version", populate_existing=True)
    assert target.purge_attempts == 1
    target.purge_after = target.created_at
    await db.commit()
    assert await lifecycle.purge_due() == 1
    assert await db.get(MemoryProviderPurgeTarget, "remote-version", populate_existing=True) is None


@pytest.mark.asyncio
async def test_lifecycle_skips_rows_claimed_by_another_worker(migrated_db, monkeypatch):
    _, db = migrated_db
    user = User(email="memory-lock@example.test", password_hash="test")  # noqa: S106
    db.add(user)
    await db.flush()
    row = MemoryRegistry(
        external_memory_id="proposal:locked",
        user_id=user.id,
        memory_level="user",
        status="pending_confirmation",
        review_expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    db.add(row)
    await db.flush()
    row_id = row.id
    await db.commit()
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    lifecycle = MemoryLifecycle(sessions, MemoryConfig.from_settings())
    monkeypatch.setattr(
        "backend.modules.memory.lifecycle.invalidate_memory_search_cache", AsyncMock()
    )
    async with sessions() as holder, holder.begin():
        await holder.scalar(
            select(MemoryRegistry).where(MemoryRegistry.id == row_id).with_for_update()
        )
        assert await lifecycle.claim_due(limit=1) == 0
    assert await lifecycle.claim_due(limit=1) == 1


@pytest.mark.asyncio
async def test_migration_refuses_to_drop_pending_provider_purge(migrated_db):
    config, db = migrated_db
    db.add(
        MemoryProviderPurgeTarget(
            external_memory_id="remote-pending",
            provider_instance_id="source-instance",
            purge_after=datetime.now(UTC),
            purge_attempts=0,
            created_at=datetime.now(UTC),
        )
    )
    await db.commit()
    with pytest.raises(RuntimeError, match="Resolve remote memory purges"):
        await asyncio.to_thread(command.downgrade, config, "0033")
