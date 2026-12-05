"""Durable memory expiry and purge on disposable PostgreSQL."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.lifecycle import MemoryLifecycle
from backend.modules.memory.models import (
    MemoryCandidateKey,
    MemoryEntity,
    MemoryEntityAlias,
    MemoryEntityLink,
    MemoryProviderPurgeTarget,
    MemoryRegistry,
    NativeMemoryImport,
)
from backend.modules.memory.sources import MemorySourceRepository
from sqlalchemy import select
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
            await connection.run_sync(NativeMemoryImport.__table__.create)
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
                        provider_instance_id="stored-instance",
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
        provider = SimpleNamespace(
            instance_id="stored-instance", delete=AsyncMock(side_effect=RuntimeError("outage"))
        )
        monkeypatch.setattr("backend.modules.memory.lifecycle.Mem0Client", lambda _config: provider)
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
                NativeMemoryImport.__table__,
                MemoryRegistry.__table__,
            ):
                await connection.run_sync(
                    lambda sync, target=table: target.drop(sync, checkfirst=True)
                )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_expiry_queues_original_import_purge(monkeypatch) -> None:
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.execute(sa.text("INSERT INTO users VALUES ('u')"))
            await connection.run_sync(MemoryRegistry.__table__.create)
            await connection.run_sync(NativeMemoryImport.__table__.create)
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
            db.add(
                MemoryRegistry(
                    id="imported-expired",
                    external_memory_id="native:imported-expired",
                    user_id="u",
                    memory_level="user",
                    status="active",
                    expires_at=datetime.now(UTC) - timedelta(minutes=1),
                )
            )
            await db.flush()
            db.add(
                NativeMemoryImport(
                    registry_id="imported-expired",
                    original_external_id="mem0-original",
                    original_provider_id="old-instance",
                    content_hash="hash",
                    version=1,
                )
            )
            await db.commit()
        lifecycle = MemoryLifecycle(
            sessions,
            replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss"),
        )
        monkeypatch.setattr(
            "backend.modules.memory.lifecycle.invalidate_memory_search_cache", AsyncMock()
        )

        assert await lifecycle.claim_due(limit=10) == 1
        async with sessions() as db:
            row = await db.get(MemoryRegistry, "imported-expired", populate_existing=True)
            assert row.status == "delete_pending"
            assert (
                await db.get(NativeMemoryImport, "imported-expired", populate_existing=True) is None
            )
            target = await db.scalar(
                select(MemoryProviderPurgeTarget).where(
                    MemoryProviderPurgeTarget.external_memory_id == "mem0-original"
                )
            )
            assert target is not None
            assert target.provider_instance_id == "old-instance"
    finally:
        async with engine.begin() as connection:
            for table in (
                MemoryEntityLink.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntity.__table__,
            ):
                await connection.run_sync(table.drop)
            await connection.run_sync(
                lambda sync: MemoryProviderPurgeTarget.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: MemoryCandidateKey.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: NativeMemoryImport.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: MemoryRegistry.__table__.drop(sync, checkfirst=True)
            )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_redact_stale_rejected_tombstones_removes_evidence_and_keys() -> None:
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
            for table in (
                MemoryEntity.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntityLink.__table__,
            ):
                await connection.run_sync(table.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            row = MemoryRegistry(
                id="legacy-rejected",
                external_memory_id="proposal:legacy-rejected",
                user_id="u",
                memory_level="user",
                status="rejected",
                proposal_content="Private rejected proposal",
                provenance_json=json.dumps({"evidence": [{"quote": "private quote"}]}),
                entities_json=json.dumps(["PrivatePerson"]),
                content_hash="private-hash",
                review_expires_at=datetime.now(UTC) + timedelta(days=1),
            )
            db.add(row)
            await db.flush()
            await MemoryCandidateIndex(db).replace(
                row.id, user_id="u", content="Private rejected proposal"
            )
            await db.commit()
        lifecycle = MemoryLifecycle(
            sessions,
            replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss"),
        )

        assert await lifecycle.redact_stale_tombstones(limit=10) == 1
        async with sessions() as db:
            row = await db.get(MemoryRegistry, "legacy-rejected", populate_existing=True)
            assert row.proposal_content is None
            assert row.provenance_json is None
            assert row.entities_json == "[]"
            assert row.content_hash is None
            assert row.review_expires_at is None
            assert (
                await db.scalar(
                    sa.select(sa.func.count())
                    .select_from(MemoryCandidateKey)
                    .where(MemoryCandidateKey.registry_id == row.id)
                )
            ) == 0
    finally:
        async with engine.begin() as connection:
            for table in (
                MemoryEntityLink.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntity.__table__,
                MemoryCandidateKey.__table__,
                MemoryRegistry.__table__,
            ):
                await connection.run_sync(table.drop, checkfirst=True)
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_revoked_source_invalidates_only_unconfirmed_proposals(monkeypatch) -> None:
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
                        id="pending-gone",
                        external_memory_id="proposal:pending-gone",
                        user_id="u",
                        agent_id="default",
                        memory_level="user",
                        status="pending_confirmation",
                        proposal_content="Private pending content",
                        provenance_json=json.dumps(
                            {
                                "source_ref": "gone",
                                "evidence": [{"source_message_id": "gone", "revision": "rev-gone"}],
                            }
                        ),
                    ),
                    MemoryRegistry(
                        id="pending-changed",
                        external_memory_id="proposal:pending-changed",
                        user_id="u",
                        agent_id="default",
                        memory_level="user",
                        status="pending_confirmation",
                        proposal_content="Private changed content",
                        provenance_json=json.dumps(
                            {
                                "source_ref": "changed",
                                "source_revision": "rev-old",
                                "evidence": [
                                    {
                                        "source_message_id": "changed",
                                        "revision": "rev-old",
                                    }
                                ],
                            }
                        ),
                    ),
                    MemoryRegistry(
                        id="pending-meeting",
                        external_memory_id="proposal:pending-meeting",
                        user_id="u",
                        agent_id="meeting",
                        memory_level="project",
                        project_id="project-1",
                        status="pending_confirmation",
                        proposal_content="Private meeting proposal",
                        provenance_json=json.dumps(
                            {
                                "source_ref": "meeting-1",
                                "evidence": [
                                    {
                                        "source_message_id": "meeting-1",
                                        "source_item_id": "decision-1",
                                        "kind": "meeting",
                                        "revision": "meeting-rev-old",
                                    }
                                ],
                            }
                        ),
                    ),
                    MemoryRegistry(
                        id="active-kept",
                        external_memory_id="native:active-kept",
                        user_id="u",
                        agent_id="default",
                        memory_level="user",
                        status="active",
                        provenance_json=json.dumps(
                            {
                                "source_ref": "active",
                                "source_revision": "rev-active",
                            }
                        ),
                    ),
                ]
            )
            await db.commit()
        lifecycle = MemoryLifecycle(
            sessions,
            replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss"),
        )

        seen: list[dict] = []

        async def source(**kwargs):
            seen.append(kwargs)
            if kwargs["message_id"] in {"gone", "meeting-1"}:
                return None
            if kwargs["message_id"] == "changed":
                return {"revision": "rev-new"}
            return {"revision": "rev-active"}

        monkeypatch.setattr(MemorySourceRepository, "resolve_source", AsyncMock(side_effect=source))

        assert await lifecycle.invalidate_revoked_sources(limit=10) == 3
        meeting_check = next(item for item in seen if item["message_id"] == "meeting-1")
        assert meeting_check["source_kind"] == "meeting"
        assert meeting_check["source_item_id"] == "decision-1"
        async with sessions() as db:
            gone = await db.get(MemoryRegistry, "pending-gone", populate_existing=True)
            changed = await db.get(MemoryRegistry, "pending-changed", populate_existing=True)
            meeting = await db.get(MemoryRegistry, "pending-meeting", populate_existing=True)
            kept = await db.get(MemoryRegistry, "active-kept", populate_existing=True)
            assert gone.status == changed.status == meeting.status == "delete_pending"
            assert gone.proposal_content is None and changed.proposal_content is None
            assert meeting.proposal_content is None
            assert gone.provenance_json is None
            assert kept.status == "active"
    finally:
        async with engine.begin() as connection:
            for table in (
                MemoryEntityLink.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntity.__table__,
                MemoryCandidateKey.__table__,
                MemoryRegistry.__table__,
            ):
                await connection.run_sync(table.drop, checkfirst=True)
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_native_purge_is_local_and_ignores_current_mode(monkeypatch) -> None:
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.execute(sa.text("INSERT INTO users VALUES ('u')"))
            await connection.run_sync(MemoryRegistry.__table__.create)
            await connection.run_sync(NativeMemoryImport.__table__.create)
            await connection.run_sync(MemoryProviderPurgeTarget.__table__.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(
                MemoryRegistry(
                    id="native-1",
                    external_memory_id="native:native-1",
                    provider_instance_id="postgres:old-embedding",
                    user_id="u",
                    memory_level="user",
                    status="delete_pending",
                    purge_after=datetime.now(UTC),
                )
            )
            await db.commit()
        lifecycle = MemoryLifecycle(
            sessions,
            replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss"),
        )
        provider = SimpleNamespace(instance_id="remote-instance", delete=AsyncMock())
        monkeypatch.setattr("backend.modules.memory.lifecycle.Mem0Client", lambda _config: provider)
        native_delete = AsyncMock()
        monkeypatch.setattr(
            "backend.modules.memory.lifecycle.delete_native_registry_rows", native_delete
        )
        monkeypatch.setattr(
            "backend.modules.memory.lifecycle.invalidate_memory_search_cache", AsyncMock()
        )

        assert await lifecycle.purge_due(limit=10) == 1
        native_delete.assert_awaited_once()
        provider.delete.assert_not_awaited()
        async with sessions() as db:
            row = await db.get(MemoryRegistry, "native-1", populate_existing=True)
            assert row.status == "deleted"
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync: MemoryProviderPurgeTarget.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: NativeMemoryImport.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: MemoryRegistry.__table__.drop(sync, checkfirst=True)
            )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["mem0_oss", "postgres", "disabled"])
async def test_remote_purge_requires_stored_provider_identity(monkeypatch, mode) -> None:
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.execute(sa.text("INSERT INTO users VALUES ('u')"))
            await connection.run_sync(MemoryRegistry.__table__.create)
            await connection.run_sync(NativeMemoryImport.__table__.create)
            await connection.run_sync(MemoryProviderPurgeTarget.__table__.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add_all(
                [
                    MemoryRegistry(
                        id="remote-missing",
                        external_memory_id="remote-missing",
                        user_id="u",
                        memory_level="user",
                        status="delete_pending",
                        purge_after=datetime.now(UTC),
                    ),
                    MemoryRegistry(
                        id="remote-other",
                        external_memory_id="remote-other",
                        provider_instance_id="old-instance",
                        user_id="u",
                        memory_level="user",
                        status="delete_pending",
                        purge_after=datetime.now(UTC),
                    ),
                ]
            )
            await db.commit()
        lifecycle = MemoryLifecycle(
            sessions,
            replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss"),
        )
        lifecycle.config = replace(lifecycle.config, provider=mode)
        provider = SimpleNamespace(
            instance_id="current-instance" if mode == "mem0_oss" else "old-instance",
            delete=AsyncMock(),
        )
        monkeypatch.setattr("backend.modules.memory.lifecycle.Mem0Client", lambda _config: provider)

        assert await lifecycle.purge_due(limit=10) == 0
        assert provider.delete.await_count == 0
        async with sessions() as db:
            for row_id in ("remote-missing", "remote-other"):
                row = await db.get(MemoryRegistry, row_id, populate_existing=True)
                assert row.status == "delete_pending"
                assert row.purge_attempts == 1
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync: MemoryProviderPurgeTarget.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: NativeMemoryImport.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: MemoryRegistry.__table__.drop(sync, checkfirst=True)
            )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_remote_purge_uses_matching_stored_instance(monkeypatch) -> None:
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.execute(sa.text("INSERT INTO users VALUES ('u')"))
            await connection.run_sync(MemoryRegistry.__table__.create)
            await connection.run_sync(NativeMemoryImport.__table__.create)
            await connection.run_sync(MemoryProviderPurgeTarget.__table__.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(
                MemoryRegistry(
                    id="remote-ok",
                    external_memory_id="remote-ok",
                    provider_instance_id="stored-instance",
                    user_id="u",
                    memory_level="user",
                    status="delete_pending",
                    purge_after=datetime.now(UTC),
                )
            )
            await db.commit()
        lifecycle = MemoryLifecycle(
            sessions,
            replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss"),
        )
        provider = SimpleNamespace(instance_id="stored-instance", delete=AsyncMock())
        monkeypatch.setattr("backend.modules.memory.lifecycle.Mem0Client", lambda _config: provider)
        monkeypatch.setattr(
            "backend.modules.memory.lifecycle.invalidate_memory_search_cache", AsyncMock()
        )

        assert await lifecycle.purge_due(limit=10) == 1
        provider.delete.assert_awaited_once_with("remote-ok")
        async with sessions() as db:
            row = await db.get(MemoryRegistry, "remote-ok", populate_existing=True)
            assert row.status == "deleted"
            assert row.provenance_json is None
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync: MemoryProviderPurgeTarget.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: NativeMemoryImport.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: MemoryRegistry.__table__.drop(sync, checkfirst=True)
            )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_stale_uncertain_operation_is_retained_for_reconciliation(
    monkeypatch,
) -> None:
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.execute(sa.text("INSERT INTO users VALUES ('u')"))
            await connection.run_sync(MemoryRegistry.__table__.create)
            await connection.run_sync(NativeMemoryImport.__table__.create)
            await connection.run_sync(MemoryCandidateKey.__table__.create)
            await connection.run_sync(MemoryProviderPurgeTarget.__table__.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(
                MemoryRegistry(
                    id="uncertain",
                    external_memory_id="operation:op-1",
                    user_id="u",
                    memory_level="user",
                    status="confirming",
                    proposal_content="Private pending content",
                    provenance_json=json.dumps({"operation_id": "op-1"}),
                    updated_at=datetime.now(UTC) - timedelta(minutes=20),
                )
            )
            await db.commit()
        lifecycle = MemoryLifecycle(
            sessions,
            replace(MemoryConfig.from_settings(), enabled=True, provider="mem0_oss"),
        )
        monkeypatch.setattr(
            "backend.modules.memory.lifecycle.invalidate_memory_search_cache", AsyncMock()
        )

        assert await lifecycle.reconcile_uncertain(limit=10) == 1
        async with sessions() as db:
            row = await db.get(MemoryRegistry, "uncertain", populate_existing=True)
            assert row.status == "delete_pending"
            assert row.proposal_content is None
            target = await db.scalar(
                select(MemoryProviderPurgeTarget).where(
                    MemoryProviderPurgeTarget.external_memory_id == "operation:op-1"
                )
            )
            assert target is not None

        provider = SimpleNamespace(delete=AsyncMock())
        monkeypatch.setattr("backend.modules.memory.lifecycle.Mem0Client", lambda _config: provider)
        assert await lifecycle.purge_due(limit=10) >= 1
        async with sessions() as db:
            row = await db.get(MemoryRegistry, "uncertain", populate_existing=True)
            assert row.status == "deleted"
            assert (
                await db.scalar(
                    select(MemoryProviderPurgeTarget).where(
                        MemoryProviderPurgeTarget.external_memory_id == "operation:op-1"
                    )
                )
                is not None
            )
        provider.delete.assert_not_awaited()
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync: MemoryProviderPurgeTarget.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: MemoryCandidateKey.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: NativeMemoryImport.__table__.drop(sync, checkfirst=True)
            )
            await connection.run_sync(
                lambda sync: MemoryRegistry.__table__.drop(sync, checkfirst=True)
            )
            await connection.execute(sa.text("DROP TABLE IF EXISTS users"))
        await engine.dispose()
