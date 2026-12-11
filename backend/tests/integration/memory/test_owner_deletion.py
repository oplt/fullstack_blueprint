"""Owner deletion removes memory and retains remote provider purge work."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from backend.modules.identity.models import User
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.lifecycle import MemoryLifecycle
from backend.modules.memory.models import (
    MemoryAuditLog,
    MemoryProviderPurgeTarget,
    MemoryRegistry,
    NativeMemoryContent,
    NativeMemoryImport,
)
from backend.modules.memory.service import MemoryService
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from alembic import command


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
    target = await db.scalar(
        select(MemoryProviderPurgeTarget)
        .where(MemoryProviderPurgeTarget.external_memory_id == "remote-version")
        .execution_options(populate_existing=True)
    )
    assert target.purge_attempts == 1
    target.purge_after = target.created_at
    await db.commit()
    assert await lifecycle.purge_due() == 1
    assert (
        await db.scalar(
            select(MemoryProviderPurgeTarget).where(
                MemoryProviderPurgeTarget.external_memory_id == "remote-version"
            )
        )
        is None
    )


@pytest.mark.asyncio
async def test_user_delete_queues_original_import_purge(migrated_db):
    _, db = migrated_db
    user = User(email="memory-import@example.test", password_hash="test")  # noqa: S106
    db.add(user)
    await db.flush()
    db.add(
        MemoryRegistry(
            id="imported",
            external_memory_id="native:imported",
            user_id=user.id,
            memory_level="user",
            status="active",
        )
    )
    await db.flush()
    db.add(
        NativeMemoryImport(
            registry_id="imported",
            original_external_id="mem0-original",
            original_provider_id="old-instance",
            content_hash="hash",
            version=1,
        )
    )
    await db.flush()
    db.add(
        MemoryRegistry(
            id="imported-rollback",
            external_memory_id="native:imported-rollback",
            user_id=user.id,
            memory_level="user",
            status="active",
        )
    )
    await db.flush()
    rollback_mapping = NativeMemoryImport(
        registry_id="imported-rollback",
        original_external_id="mem0-rollback",
        original_provider_id="old-instance",
        content_hash="hash",
        version=1,
        purge_on_delete=False,
    )
    db.add(rollback_mapping)
    await db.flush()
    await db.delete(rollback_mapping)
    await db.commit()
    assert (await db.scalars(select(MemoryProviderPurgeTarget))).all() == []

    await db.delete(user)
    await db.commit()

    targets = (await db.scalars(select(MemoryProviderPurgeTarget))).all()
    assert [row.external_memory_id for row in targets] == ["mem0-original"]
    assert targets[0].provider_instance_id == "old-instance"


@pytest.mark.asyncio
async def test_forget_middle_imported_version_purges_entire_original_chain(
    migrated_db, monkeypatch
):
    _, db = migrated_db
    user = User(email="memory-chain@example.test", password_hash="test")  # noqa: S106
    db.add(user)
    await db.flush()
    user_id = user.id
    for version, status in ((1, "superseded"), (2, "corrected"), (3, "active")):
        row_id = f"imported-{version}"
        db.add(
            MemoryRegistry(
                id=row_id,
                external_memory_id=f"native:{row_id}",
                user_id=user_id,
                agent_id="default",
                memory_level="user",
                status=status,
                version=version,
                supersedes_external_id=(f"native:imported-{version - 1}" if version > 1 else None),
                corrected_by_external_id=(
                    f"native:imported-{version + 1}" if version < 3 else None
                ),
            )
        )
    await db.flush()
    for version in (1, 2, 3):
        db.add(
            NativeMemoryImport(
                registry_id=f"imported-{version}",
                original_external_id=f"mem0-{version}",
                original_provider_id="old-instance",
                content_hash="hash",
                version=version,
            )
        )
    await db.commit()
    monkeypatch.setattr(
        "backend.modules.memory.service.invalidate_memory_search_cache", AsyncMock()
    )
    config = replace(
        MemoryConfig.from_settings(), enabled=True, provider="postgres", audit_enabled=False
    )
    await MemoryService(db, config).forget(
        user_id=user_id, memory_id="native:imported-2", reason="test"
    )

    rows = (await db.scalars(select(MemoryRegistry).order_by(MemoryRegistry.version))).all()
    assert [row.status for row in rows] == ["deleted"] * 3
    assert (await db.scalars(select(NativeMemoryImport))).all() == []
    targets = (await db.scalars(select(MemoryProviderPurgeTarget))).all()
    assert {(row.external_memory_id, row.provider_instance_id) for row in targets} == {
        (f"mem0-{version}", "old-instance") for version in (1, 2, 3)
    }


@pytest.mark.asyncio
async def test_user_delete_preserves_inflight_operation_marker(migrated_db):
    _, db = migrated_db
    user = User(email="memory-inflight@example.test", password_hash="test")  # noqa: S106
    db.add(user)
    await db.flush()
    db.add(
        MemoryRegistry(
            id="inflight",
            external_memory_id="proposal:inflight",
            user_id=user.id,
            memory_level="user",
            status="confirming",
            provenance_json=json.dumps({"operation_id": "review:inflight:1"}),
        )
    )
    await db.commit()

    await db.delete(user)
    await db.commit()

    targets = (await db.scalars(select(MemoryProviderPurgeTarget))).all()
    assert [row.external_memory_id for row in targets] == ["operation:review:inflight:1"]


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
        await asyncio.to_thread(command.downgrade, config, "base")


@pytest.mark.asyncio
async def test_migration_refuses_to_drop_remote_provider_identities(migrated_db):
    config, db = migrated_db
    db.add(
        MemoryRegistry(
            external_memory_id="remote-preserved",
            provider_instance_id="source-instance",
            memory_level="user",
            status="active",
        )
    )
    await db.commit()
    with pytest.raises(RuntimeError, match="Export provider identities"):
        await asyncio.to_thread(command.downgrade, config, "base")
