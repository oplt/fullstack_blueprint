"""Durable memory expiry and purge on disposable PostgreSQL."""

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.lifecycle import MemoryLifecycle
from backend.modules.memory.models import (
    MemoryCandidateKey,
    MemoryEntity,
    MemoryEntityAlias,
    MemoryEntityLink,
    MemoryProviderPurgeTarget,
    MemoryRegistry,
)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.mark.asyncio
async def test_expiry_tombstones_then_retries_provider_purge(monkeypatch) -> None:
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.execute(sa.text("INSERT INTO users VALUES ('u')"))
            await connection.run_sync(MemoryRegistry.__table__.create)
            await connection.run_sync(MemoryCandidateKey.__table__.create)
            await connection.run_sync(MemoryProviderPurgeTarget.__table__.create)
            for table in (
                MemoryEntity.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntityLink.__table__,
            ):
                await connection.run_sync(table.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add_all(
                [
                    MemoryRegistry(
                        id="expired",
                        external_memory_id="old-expired",
                        user_id="u",
                        memory_level="user",
                        status="active",
                        expires_at=datetime.now(UTC) - timedelta(minutes=1),
                    ),
                    MemoryRegistry(
                        id="pending",
                        external_memory_id="proposal:pending",
                        user_id="u",
                        memory_level="user",
                        status="pending_confirmation",
                        proposal_content="Private proposal",
                        review_expires_at=datetime.now(UTC) - timedelta(minutes=1),
                    ),
                ]
            )
            await db.commit()
        config = replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss")
        lifecycle = MemoryLifecycle(sessions, config)
        provider = SimpleNamespace(delete=AsyncMock(side_effect=RuntimeError("outage")))
        monkeypatch.setattr(lifecycle, "_provider", lambda _db: provider)
        monkeypatch.setattr(
            "backend.modules.memory.lifecycle.invalidate_memory_search_cache", AsyncMock()
        )

        assert await lifecycle.claim_due(limit=10) == 2
        async with sessions() as db:
            expired = await db.get(MemoryRegistry, "expired")
            pending = await db.get(MemoryRegistry, "pending")
            assert expired.status == pending.status == "delete_pending"
            assert pending.proposal_content is None
            assert expired.provenance_json is None
            assert expired.entities_json == "[]"
        assert await lifecycle.purge_due(limit=10) == 1
        async with sessions() as db:
            expired = await db.get(MemoryRegistry, "expired")
            pending = await db.get(MemoryRegistry, "pending")
            assert expired.status == "delete_pending" and expired.purge_attempts == 1
            assert pending.status == "deleted"
        provider.delete.side_effect = None
        async with sessions() as db:
            expired = await db.get(MemoryRegistry, "expired")
            expired.purge_after = datetime.now(UTC) - timedelta(seconds=1)
            await db.commit()
        assert await lifecycle.purge_due(limit=10) == 1
        async with sessions() as db:
            assert (await db.get(MemoryRegistry, "expired")).status == "deleted"
    finally:
        async with engine.begin() as connection:
            for table in (
                MemoryEntityLink.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntity.__table__,
                MemoryCandidateKey.__table__,
                MemoryProviderPurgeTarget.__table__,
                MemoryRegistry.__table__,
            ):
                await connection.run_sync(
                    lambda sync, target=table: target.drop(sync, checkfirst=True)
                )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()
