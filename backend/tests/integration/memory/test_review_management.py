"""Review transitions against an explicitly disposable PostgreSQL database."""

import asyncio
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import sqlalchemy as sa
from backend.modules.memory import review as review_module
from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemoryMetadata, MemoryType
from backend.modules.memory.management import MemoryManagement
from backend.modules.memory.models import (
    MemoryCandidateKey,
    MemoryEntity,
    MemoryEntityAlias,
    MemoryEntityLink,
    MemoryRegistry,
)
from backend.modules.memory.repository import MemoryRegistryRepository
from backend.modules.memory.review import MemoryReview
from backend.tests.unit.memory.test_service_flow import _service
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest_asyncio.fixture
async def review_database():
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Requires an explicitly disposable PostgreSQL database")
    engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
        await connection.execute(sa.text("INSERT INTO users VALUES ('user-1'), ('other')"))
        await connection.execute(
            sa.text("CREATE TABLE project_members (project_id VARCHAR, user_id VARCHAR)")
        )
        await connection.run_sync(MemoryRegistry.__table__.create)
        await connection.run_sync(MemoryCandidateKey.__table__.create)
        for table in (
            MemoryEntity.__table__,
            MemoryEntityAlias.__table__,
            MemoryEntityLink.__table__,
        ):
            await connection.run_sync(table.create)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        async with engine.begin() as connection:
            for table in (
                MemoryEntityLink.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntity.__table__,
            ):
                await connection.run_sync(table.drop)
            await connection.run_sync(MemoryCandidateKey.__table__.drop)
            await connection.run_sync(MemoryRegistry.__table__.drop)
            await connection.execute(sa.text("DROP TABLE project_members, users"))
        await engine.dispose()


def service_for(db, monkeypatch, provider=None):
    service, fallback = _service(monkeypatch, payload={})
    service.db = db
    service.registry_repo = MemoryRegistryRepository(db)
    service.mem0 = provider or fallback
    service.mem0.available = True
    monkeypatch.setattr(review_module, "invalidate_memory_search_cache", AsyncMock())
    return service


async def propose(service, content="The user prefers concise examples."):
    return await service.remember(
        user_id="user-1",
        agent_id="default",
        content=content,
        memory_level="user",
        status="pending_confirmation",
        confidence=0.9,
    )


@pytest.mark.asyncio
async def test_review_ownership_expiry_rejection_and_local_forget(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)
        again = await propose(service)
        assert pending.memory_id == again.memory_id
        assert not service.mem0.added
        item = await service.get_memory(user_id="user-1", memory_id=pending.memory_id)
        assert item.status == "pending_confirmation" and item.content_available
        reviewer = MemoryReview(service)
        with pytest.raises(HTTPException) as error:
            await reviewer.confirm("other", pending.memory_id, 1)
        assert error.value.status_code == 404
        rejected = await reviewer.reject("user-1", pending.memory_id, 1)
        assert rejected.status == "rejected" and not rejected.content_available
        assert (await reviewer.reject("user-1", pending.memory_id, 1)).status == "rejected"
        service.mem0.delete = AsyncMock()
        await service.forget(user_id="user-1", memory_id=pending.memory_id, reason="test")
        service.mem0.delete.assert_not_awaited()
        assert (
            await service.get_memory(user_id="user-1", memory_id=pending.memory_id)
        ).status == "deleted"

        pending = await propose(service, "The user likes detailed examples.")
        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        row.review_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.commit()
        assert (
            await service.get_memory(user_id="user-1", memory_id=pending.memory_id)
        ).status == "expired"
        with pytest.raises(HTTPException) as error:
            await reviewer.confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 410
        await service.forget(user_id="user-1", memory_id=pending.memory_id, reason="expired")
        service.mem0.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_concurrent_confirmation_and_retries_publish_once(review_database, monkeypatch):
    entered, finish = asyncio.Event(), asyncio.Event()
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        service.config = replace(service.config, consolidation_enabled=True)
        old = MemoryRegistry(
            id="old",
            external_memory_id="old",
            user_id="user-1",
            agent_id="default",
            memory_level="user",
            memory_type="fact",
            status="active",
            confidence=0.9,
        )
        db.add(old)
        await db.commit()
        service.mem0.existing.append(
            MemoryItem(
                id="old",
                content="The user prefers lengthy examples.",
                metadata=MemoryMetadata(MemoryLevel.USER, MemoryType.FACT, "user-1", "default"),
            )
        )
        pending = await propose(service)
        original_add = service.mem0.add

        async def add(**kwargs):
            entered.set()
            await finish.wait()
            result = await original_add(**kwargs)
            service.mem0.existing.append(
                MemoryItem(
                    id=result["id"],
                    content=kwargs["content"],
                    metadata=MemoryMetadata(MemoryLevel.USER, MemoryType.FACT, "user-1", "default"),
                )
            )
            return result

        service.mem0.add = add
        task = asyncio.create_task(MemoryReview(service).confirm("user-1", pending.memory_id, 1))
        await asyncio.wait_for(entered.wait(), 3)
        try:
            async with review_database() as other_db:
                other = service_for(other_db, monkeypatch, service.mem0)
                with pytest.raises(HTTPException) as error:
                    await MemoryReview(other).confirm("user-1", pending.memory_id, 1)
                assert error.value.status_code == 409
        finally:
            finish.set()
        result = await task
        assert result.id == pending.memory_id and result.status == "active"
        assert result.metadata.version == 2 and result.metadata.consent_status == "explicit"
        assert result.metadata.confidence == 0.9
        assert (await MemoryReview(service).confirm("user-1", pending.memory_id, 1)).id == result.id
        assert len(service.mem0.added) == 1
        assert service.mem0.search_calls  # Approval rechecks fresh consolidation candidates.
        await db.refresh(old)
        assert old.status == "active"  # ADD-only review never supersedes a prior preference.
        assert (await db.scalar(sa.select(sa.func.count()).select_from(MemoryCandidateKey))) > 0
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 2)
        assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_unknown_provider_write_outcome_is_not_replayed(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)
        service.mem0.add = AsyncMock(side_effect=TimeoutError())
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 503
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 409
        service.mem0.add.assert_awaited_once()
        assert (
            await service.get_memory(user_id="user-1", memory_id=pending.memory_id)
        ).status == "approval_uncertain"


@pytest.mark.asyncio
async def test_export_is_complete_across_scopes_without_content_dedup(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        service.project_access.filter_accessible_project_ids = AsyncMock(return_value={"p"})
        await db.execute(sa.text("INSERT INTO project_members VALUES ('p', 'user-1')"))
        for number in range(260):
            db.add(
                MemoryRegistry(
                    id=f"r-{number:04d}",
                    external_memory_id=f"external-{number}",
                    user_id="user-1",
                    memory_level="project" if number % 3 == 0 else "session",
                    project_id="p" if number % 3 == 0 else None,
                    agent_id=f"a-{number % 5}",
                    run_id=f"run-{number % 7}",
                    memory_type="fact",
                    status="pending_confirmation",
                    proposal_content="Identical content across scopes.",
                )
            )
        db.add(
            MemoryRegistry(
                id="revoked",
                external_memory_id="revoked",
                user_id="user-1",
                memory_level="project",
                project_id="revoked",
                status="active",
            )
        )

        db.add(
            MemoryRegistry(
                id="missing",
                external_memory_id="missing",
                user_id="user-1",
                memory_level="user",
                status="active",
            )
        )
        await db.commit()
        rows = [item async for item in MemoryManagement(service).export_rows("user-1")]
        assert len(rows) == 261 and len({item.id for item in rows}) == 261
        assert sum(item.content_available for item in rows) == 260
        assert {item.metadata.agent_id for item in rows if item.content_available} == {
            f"a-{n}" for n in range(5)
        }
        assert {item.metadata.project_id for item in rows if item.content_available} == {None, "p"}
        assert "registry:revoked" not in {item.id for item in rows}


@pytest.mark.asyncio
async def test_confirmation_rechecks_confidence_consent_and_project_access(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)
        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        row.confidence = 0.1
        await db.commit()
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 422 and row.confidence == 0.1
        row.confidence, row.consent_status = 0.9, "withdrawn"
        await db.commit()
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 422
        row.consent_status, row.project_id, row.memory_level = "implicit", "revoked", "project"
        await db.commit()
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 404
        assert not service.mem0.added
