"""Review transitions against an explicitly disposable PostgreSQL database."""

import asyncio
import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
import sqlalchemy as sa
from backend.modules.memory import jobs
from backend.modules.memory import review as review_module
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.domain import (
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryType,
    MemoryWriteResult,
)
from backend.modules.memory.management import MemoryManagement
from backend.modules.memory.models import (
    MemoryCandidateKey,
    MemoryEntity,
    MemoryEntityAlias,
    MemoryEntityLink,
    MemoryExtractionReceipt,
    MemoryProviderPurgeTarget,
    MemoryRegistry,
    NativeMemoryImport,
)
from backend.modules.memory.provider import Mem0Client
from backend.modules.memory.repository import MemoryRegistryRepository
from backend.modules.memory.review import MemoryReview
from backend.tests.integration.memory.test_jobs import _TASK_PAYLOAD, _ExtractionRedis
from backend.tests.unit.memory.test_service_flow import _FakeMem0, _service
from fastapi import HTTPException
from redis.asyncio import Redis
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
        await connection.run_sync(MemoryExtractionReceipt.__table__.create)
        await connection.run_sync(MemoryCandidateKey.__table__.create)
        await connection.run_sync(MemoryProviderPurgeTarget.__table__.create)
        await connection.run_sync(NativeMemoryImport.__table__.create)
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
            await connection.run_sync(MemoryProviderPurgeTarget.__table__.drop)
            await connection.run_sync(MemoryCandidateKey.__table__.drop)
            await connection.run_sync(NativeMemoryImport.__table__.drop)
            await connection.run_sync(MemoryRegistry.__table__.drop)
            await connection.run_sync(MemoryExtractionReceipt.__table__.drop)
            await connection.execute(sa.text("DROP TABLE project_members, users"))
        await engine.dispose()


class _ReviewProvider(_FakeMem0, Mem0Client):
    """Use deterministic IO with the production remote provider transaction path."""

    available = True
    instance_id = "test-instance"

    async def add(self, **kwargs):
        result = await super().add(**kwargs)
        self.existing.append(
            MemoryItem(
                id=result["id"],
                content=kwargs["content"],
                metadata=MemoryMetadata(
                    MemoryLevel(kwargs["memory_level"]),
                    MemoryType(kwargs["metadata"].get("memory_type", "fact")),
                    kwargs["user_id"],
                    kwargs["agent_id"],
                ),
            )
        )
        return result


def service_for(db, monkeypatch, provider=None):
    service, _fallback = _service(monkeypatch, payload={})
    service.db = db
    service.registry_repo = MemoryRegistryRepository(db)
    service.mem0 = provider or _ReviewProvider()
    service.mem0.available = True
    monkeypatch.setattr(review_module, "invalidate_memory_search_cache", AsyncMock())
    return service


async def propose(service, content="The user prefers concise examples."):
    return await service.remember(
        user_id="user-1",
        agent_id="default",
        content=content,
        source="manual",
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
        rejected_row = await service.registry_repo.get_by_external_id(pending.memory_id)
        await db.refresh(rejected_row)
        assert rejected_row.proposal_content is None
        assert rejected_row.provenance_json is None
        assert rejected_row.entities_json == "[]"
        assert rejected_row.content_hash is None
        service.mem0.delete = AsyncMock()
        await service.forget(user_id="user-1", memory_id=pending.memory_id, reason="test")
        service.mem0.delete.assert_not_awaited()
        deleted_row = await service.registry_repo.get_by_external_id(pending.memory_id)
        await db.refresh(deleted_row)
        assert deleted_row.proposal_content is None
        assert deleted_row.provenance_json is None
        assert deleted_row.entities_json == "[]"
        assert deleted_row.content_hash is None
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
async def test_concurrent_proposal_registration_creates_one_row(review_database, monkeypatch):
    async def propose_isolated():
        async with review_database() as db:
            return await propose(service_for(db, monkeypatch))

    first, second = await asyncio.gather(propose_isolated(), propose_isolated())

    assert first.memory_id == second.memory_id
    async with review_database() as db:
        total = await db.scalar(
            sa.select(sa.func.count())
            .select_from(MemoryRegistry)
            .where(MemoryRegistry.status == "pending_confirmation")
        )
    assert total == 1


@pytest.mark.asyncio
async def test_replay_after_reject_does_not_recreate_proposal(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)
        rejected = await MemoryReview(service).reject("user-1", pending.memory_id, 1)
        assert rejected.status == "rejected"

        replay = await propose(service)

        assert replay.memory_id == pending.memory_id
        assert replay.accepted is False
        assert replay.rejection_reason == "proposal_rejected"
        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        assert row.status == "rejected"
        assert row.proposal_content is None


@pytest.mark.asyncio
async def test_worker_replay_after_redis_loss_and_forget(review_database, monkeypatch):
    redis_url = os.environ.get("MEMORY_EXTRACTION_TEST_REDIS_URL")
    redis = Redis.from_url(redis_url) if redis_url else _ExtractionRedis()
    loop = asyncio.get_running_loop()
    generations = []

    def worker_service(db):
        service = service_for(db, monkeypatch)
        service.config = replace(service.config, provider="postgres")
        service.source_repo.resolve_source = AsyncMock(
            return_value={
                "content": "I prefer FastAPI examples.",
                "revision": "test-source-revision",
                "kind": "chat",
            }
        )
        # A second generation could paraphrase the same fact.
        service.extractor._gateway.payload = {
            "memories": [
                {
                    "content": f"The user prefers FastAPI examples (variant {len(generations)}).",
                    "memory_type": "preference",
                    "confidence": 0.9,
                }
            ]
        }
        generate = AsyncMock(wraps=service.extractor._gateway.generate)
        service.extractor._gateway.generate = generate
        if not generations:
            process = service.process_turn_memories

            async def fail_after_staging(**kwargs):
                results = await process(**kwargs)
                assert results[0].accepted
                return [
                    *results,
                    MemoryWriteResult(
                        "", MemoryLevel.USER, MemoryType.FACT, False, "native_write_failed"
                    ),
                ]

            service.process_turn_memories = fail_after_staging
        generations.append(generate)
        return service

    monkeypatch.setattr("backend.core.db.session.SessionLocal", review_database)
    monkeypatch.setattr("backend.modules.memory.service.MemoryService", worker_service)
    monkeypatch.setattr(jobs, "get_redis_client", lambda: redis)
    monkeypatch.setattr(
        jobs,
        "run_async_in_sync_context",
        lambda coro: asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=10),
    )

    async def deliver():
        await asyncio.to_thread(
            jobs.extract_turn_memories_sync,
            **{**_TASK_PAYLOAD, "source_revision": "test-source-revision"},
        )

    with pytest.raises(RuntimeError, match="retryable write failures"):
        await deliver()
    async with review_database() as db:
        assert (await db.scalars(sa.select(MemoryExtractionReceipt))).all() == []
        assert (await db.scalars(sa.select(MemoryRegistry))).all() == []
    await deliver()
    async with review_database() as db:
        row = (await db.scalars(sa.select(MemoryRegistry))).one()
        await service_for(db, monkeypatch).forget(
            user_id="user-1", memory_id=f"registry:{row.id}", reason="forget"
        )
    if isinstance(redis, Redis):
        key = jobs._completion_key(
            "user-1", "default", "run-1", None, None, "message-1", None, "test-source-revision"
        )
        assert await redis.delete(key) == 1
    else:
        redis.values.clear()
    await deliver()
    async with review_database() as db:
        assert list(await db.scalars(sa.select(MemoryRegistry.status))) == ["deleted"]
    assert [call.await_count for call in generations] == [1, 1, 0]
    if isinstance(redis, Redis):
        await redis.delete(key)
        await redis.aclose()


@pytest.mark.asyncio
async def test_receipt_replay_and_owner_erasure(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        assert await service.registry_repo.claim_extraction("user-1", "chat", "message", "revision")
        await service.remember(
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise examples.",
            memory_level="user",
            status="pending_confirmation",
            confidence=0.9,
            source="chat",
            source_ref="message",
            provenance_extra={"source_revision": "revision"},
        )

        claim = service.registry_repo.claim_extraction
        assert not await claim("user-1", "chat", "message", "revision")
        assert await claim("user-1", "chat", "another-message", "revision")
        assert await claim("user-1", "chat", "message", "another-revision")
        await db.execute(sa.text("DELETE FROM users WHERE id='user-1'"))
        assert (await db.scalars(sa.select(MemoryExtractionReceipt))).all() == []


@pytest.mark.asyncio
async def test_concurrent_source_claim_rolls_back_with_first_attempt(review_database):
    async with review_database() as first, review_database() as second:
        key = ("user-1", "chat", "message", "revision")
        assert await MemoryRegistryRepository(first).claim_extraction(*key)
        retry = asyncio.create_task(MemoryRegistryRepository(second).claim_extraction(*key))
        await first.rollback()
        assert await asyncio.wait_for(retry, timeout=5)
        await second.commit()
        assert not await MemoryRegistryRepository(first).claim_extraction(*key)


@pytest.mark.asyncio
async def test_distinct_event_sources_with_identical_text_remain_separate(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)

        async def event(source_ref):
            return await service.remember(
                user_id="user-1",
                agent_id="default",
                content="Completed the review.",
                memory_level="episodic",
                memory_type="event",
                confidence=0.9,
                source="chat",
                source_ref=source_ref,
                status="pending_confirmation",
                provenance_extra={"source_revision": "same-text-revision"},
            )

        first, second = await event("one"), await event("two")
        assert first.accepted and second.accepted
        assert first.registry_id != second.registry_id
        assert (await event("one")).registry_id == first.registry_id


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
async def test_confirmation_rechecks_source_availability_and_revision(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="A sourced fact.",
            memory_level="user",
            memory_type="fact",
            status="pending_confirmation",
            source_ref="message-1",
            provenance_extra={
                "source_revision": "revision-old",
                "evidence": [{"source_message_id": "message-1"}],
            },
            confidence=0.9,
        )
        assert pending.accepted
        service.source_repo.resolve_source = AsyncMock(return_value=None)
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 409

        service.source_repo.resolve_source = AsyncMock(
            return_value={
                "content": "A changed fact.",
                "source_message_id": "message-1",
                "kind": "chat",
                "revision": "revision-new",
                "quote": "A changed fact.",
            }
        )
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_exact_dedup_query_filters_consent_provider_and_scope(review_database):
    async with review_database() as db:
        repo = MemoryRegistryRepository(db)
        rows = [
            MemoryRegistry(
                id="implicit",
                external_memory_id="implicit",
                provider_instance_id="test-instance",
                user_id="user-1",
                memory_level="user",
                memory_type="preference",
                status="active",
                consent_status="implicit",
                content_hash="same-hash",
            ),
            MemoryRegistry(
                id="explicit",
                external_memory_id="explicit",
                provider_instance_id="test-instance",
                user_id="user-1",
                memory_level="user",
                memory_type="preference",
                status="active",
                consent_status="explicit",
                content_hash="same-hash",
            ),
            MemoryRegistry(
                id="foreign-provider",
                external_memory_id="foreign-provider",
                provider_instance_id="other-instance",
                user_id="user-1",
                memory_level="user",
                memory_type="preference",
                status="active",
                consent_status="explicit",
                content_hash="same-hash",
            ),
            MemoryRegistry(
                id="foreign-user",
                external_memory_id="foreign-user",
                provider_instance_id="test-instance",
                user_id="other",
                memory_level="user",
                memory_type="preference",
                status="active",
                consent_status="explicit",
                content_hash="same-hash",
            ),
        ]
        db.add_all(rows)
        await db.commit()

        explicit = await repo.find_active_duplicates(
            user_id="user-1",
            content_hash="same-hash",
            memory_level="user",
            memory_type="preference",
            consent_status="explicit",
            provider_is_native=False,
            provider_instance_id="test-instance",
            valid_from=None,
        )
        assert [row.id for row in explicit] == ["explicit"]

        compatible = await repo.find_active_duplicates(
            user_id="user-1",
            content_hash="same-hash",
            memory_level="user",
            memory_type="preference",
            consent_status="implicit",
            provider_is_native=False,
            provider_instance_id="test-instance",
            valid_from=None,
        )
        assert {row.id for row in compatible} == {"implicit", "explicit"}


@pytest.mark.asyncio
async def test_confirmation_of_equivalent_proposal_reuses_existing_record(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        service.config = replace(service.config, consolidation_enabled=True)
        existing = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
        )
        service.mem0.existing.append(
            MemoryItem(
                id=existing.memory_id,
                content="The user prefers concise answers.",
                metadata=MemoryMetadata(MemoryLevel.USER, MemoryType.FACT, "user-1", "default"),
            )
        )
        proposal = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
            status="pending_confirmation",
            confidence=0.9,
        )
        added_before = len(service.mem0.added)

        confirmed = await MemoryReview(service).confirm("user-1", proposal.memory_id, 1)

        assert confirmed.content == "The user prefers concise answers."
        assert confirmed.metadata.version == 1
        assert len(service.mem0.added) == added_before
        retry = await MemoryReview(service).confirm("user-1", proposal.memory_id, 1)
        assert retry.id == confirmed.id

        rows = list((await db.scalars(sa.select(MemoryRegistry))).all())
        assert len([row for row in rows if row.status == "active"]) == 1
        proposal_row = await service.registry_repo.get_by_external_id(proposal.memory_id)
        assert proposal_row.status == "deleted"
        assert proposal_row.proposal_content is None
        assert json.loads(proposal_row.provenance_json)["resolution"] == "duplicate"


@pytest.mark.asyncio
async def test_reject_redacts_proposal_evidence_and_search_keys(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)
        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        row.provenance_json = json.dumps(
            {"evidence": [{"quote": "private source quote"}], "source_ref": "message-1"}
        )
        row.entities_json = json.dumps(["PrivatePerson"])
        row.content_hash = "private-hash"
        await db.commit()
        await MemoryCandidateIndex(db).replace(
            row.id, user_id="user-1", content="The user prefers concise examples."
        )

        await MemoryReview(service).reject("user-1", pending.memory_id, 1)

        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        assert row.status == "rejected"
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


@pytest.mark.asyncio
async def test_concurrent_reject_and_confirm_are_version_fenced(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)

        async def reject_once():
            async with review_database() as other_db:
                other = service_for(other_db, monkeypatch, service.mem0)
                try:
                    return await MemoryReview(other).reject("user-1", pending.memory_id, 1)
                except HTTPException as error:
                    return error.status_code

        async def confirm_once():
            async with review_database() as other_db:
                other = service_for(other_db, monkeypatch, service.mem0)
                try:
                    return await MemoryReview(other).confirm("user-1", pending.memory_id, 1)
                except HTTPException as error:
                    return error.status_code

        results = await asyncio.gather(reject_once(), confirm_once())
        assert any(result == 409 for result in results)

        async with review_database() as verify_db:
            row = await verify_db.get(MemoryRegistry, pending.registry_id, populate_existing=True)
        assert row.status in {"rejected", "active"}


@pytest.mark.asyncio
async def test_concurrent_corrections_create_one_successor(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        created = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
        )

        async def correct_once():
            async with review_database() as other_db:
                other = service_for(other_db, monkeypatch, service.mem0)
                try:
                    result = await other.correct(
                        user_id="user-1",
                        memory_id=created.memory_id,
                        content="The user prefers detailed answers.",
                        reason="concurrent correction",
                        expected_version=1,
                    )
                    return result.accepted
                except HTTPException as error:
                    return error.status_code

        async with asyncio.timeout(5):
            results = await asyncio.gather(correct_once(), correct_once())
        successes = [value for value in results if value is True]
        conflicts = [value for value in results if value == 409]
        assert len(successes) == 1 and len(conflicts) == 1

        async with review_database() as verify_db:
            rows = list((await verify_db.scalars(sa.select(MemoryRegistry))).all())
        active = [row for row in rows if row.status == "active"]
        assert len(active) == 1
        successor = active[0]
        predecessor = next(row for row in rows if row.external_memory_id == created.memory_id)
        assert successor.version == 2
        assert successor.supersedes_external_id == created.memory_id
        assert predecessor.status == "corrected"
        assert predecessor.corrected_by_external_id == successor.external_memory_id
        assert len([row for row in rows if row.supersedes_external_id == created.memory_id]) == 1


@pytest.mark.asyncio
async def test_concurrent_forget_and_correction_leave_no_active_chain(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        created = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
        )

        async def correct_once():
            async with review_database() as other_db:
                other = service_for(other_db, monkeypatch, service.mem0)
                try:
                    result = await other.correct(
                        user_id="user-1",
                        memory_id=created.memory_id,
                        content="The user prefers detailed answers.",
                        reason="concurrent correction",
                        expected_version=1,
                    )
                    return ("corrected", result.accepted)
                except HTTPException as error:
                    return ("conflict", error.status_code)

        async def forget_once():
            async with review_database() as other_db:
                other = service_for(other_db, monkeypatch, service.mem0)
                await other.forget(
                    user_id="user-1",
                    memory_id=created.memory_id,
                    reason="concurrent forget",
                )
                return "forgotten"

        results = await asyncio.gather(correct_once(), forget_once())
        assert "forgotten" in results
        async with review_database() as verify_db:
            rows = list((await verify_db.scalars(sa.select(MemoryRegistry))).all())
        assert all(row.status != "active" for row in rows)
        assert len([row for row in rows if row.supersedes_external_id == created.memory_id]) <= 1


@pytest.mark.asyncio
async def test_review_finalize_failure_enqueues_known_remote_purge(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)
        monkeypatch.setattr(
            review_module.MemoryCandidateIndex,
            "replace",
            AsyncMock(side_effect=RuntimeError("database unavailable")),
        )

        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)

        assert error.value.status_code == 503
        targets = (await db.scalars(sa.select(MemoryProviderPurgeTarget))).all()
        assert [row.external_memory_id for row in targets] == ["memory-1"]
        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        assert row.status == "deleted"
        assert row.proposal_content is None


@pytest.mark.asyncio
async def test_forget_uncertain_approval_redacts_and_retains_operation(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)
        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        row.status = "approval_uncertain"
        row.provider_instance_id = "original-instance"
        row.provenance_json = json.dumps({"operation_id": "review:row:1"})
        await db.commit()

        await service.forget(user_id="user-1", memory_id=pending.memory_id, reason="user_forget")

        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        assert row.status == "deleted"
        assert row.proposal_content is None
        assert row.provenance_json is None
        target = await db.scalar(
            sa.select(MemoryProviderPurgeTarget).where(
                MemoryProviderPurgeTarget.external_memory_id == "operation:review:row:1"
            )
        )
        assert target is not None
        assert target.provider_instance_id == "original-instance"


@pytest.mark.asyncio
async def test_direct_remote_write_stages_then_adopts_success(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)

        result = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="A durable direct fact.",
            memory_level="user",
            memory_type="fact",
        )

        assert result.accepted is True and result.memory_id == "memory-1"
        rows = (await db.scalars(sa.select(MemoryRegistry))).all()
        assert len(rows) == 1
        assert rows[0].status == "active"
        assert rows[0].external_memory_id == "memory-1"
        assert rows[0].provider_instance_id == "test-instance"
        assert (await db.scalars(sa.select(MemoryProviderPurgeTarget))).all() == []


@pytest.mark.asyncio
async def test_forget_during_publication_retains_returned_provider_id(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        pending = await propose(service)

        async def forget_before_ack(**kwargs):
            async with review_database() as concurrent:
                other = service_for(concurrent, monkeypatch)
                staged = await other.registry_repo.get_by_external_id(pending.memory_id)
                assert staged.provider_instance_id == "test-instance"
                assert (
                    json.loads(staged.provenance_json)["operation_id"]
                    == kwargs["metadata"]["operation_id"]
                )
                await other.forget(user_id="user-1", memory_id=pending.memory_id, reason="forget")
            return {"id": "ack-after-forget"}

        service.mem0.add = AsyncMock(side_effect=forget_before_ack)
        with pytest.raises(HTTPException) as error:
            await MemoryReview(service).confirm("user-1", pending.memory_id, 1)
        assert error.value.status_code == 503
        row = await service.registry_repo.get_by_external_id(pending.memory_id)
        assert (
            row.status == "deleted" and row.proposal_content is None and row.provenance_json is None
        )
        target = await db.scalar(
            sa.select(MemoryProviderPurgeTarget).where(
                MemoryProviderPurgeTarget.external_memory_id == "ack-after-forget"
            )
        )
        assert target.provider_instance_id == "test-instance"


@pytest.mark.asyncio
async def test_purge_target_collision_cannot_bind_unknown_provider(review_database):
    async with review_database() as db:
        repo = MemoryRegistryRepository(db)
        await repo.enqueue_purge_target(external_memory_id="same-id", provider_instance_id=None)
        await db.commit()
        await repo.enqueue_purge_target(
            external_memory_id="same-id", provider_instance_id="current"
        )
        await repo.enqueue_purge_target(
            external_memory_id="same-id", provider_instance_id="current"
        )
        assert set(await db.scalars(sa.select(MemoryProviderPurgeTarget.provider_instance_id))) == {
            None,
            "current",
        }


@pytest.mark.asyncio
async def test_bulk_forget_is_atomic_across_pages(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        await propose(service)
        first_page = service.registry_repo.list_for_user_batch

        async def fail_second_page(user_id, **kwargs):
            if kwargs["after"] is not None:
                raise RuntimeError("interrupted batch")
            return await first_page(user_id, **kwargs)

        monkeypatch.setattr(service.registry_repo, "list_for_user_batch", fail_second_page)
        with pytest.raises(RuntimeError, match="interrupted batch"):
            await service.forget_all(user_id="user-1", reason="bulk")
    async with review_database() as db:
        assert await db.scalar(sa.select(MemoryRegistry.status)) == "pending_confirmation"


@pytest.mark.asyncio
async def test_native_forget_defers_failed_cleanup_without_loading_embedder(
    review_database, monkeypatch
):
    async with review_database() as db:
        existing = service_for(db, monkeypatch)
        row = MemoryRegistry(
            id="one",
            external_memory_id="native:one",
            user_id="user-1",
            memory_level="user",
            status="active",
        )
        db.add(row)
        await db.commit()
        from backend.modules.memory.service import MemoryService  # noqa: PLC0415

        def unexpected_embedder():
            raise AssertionError("deletion initialized embedding service")

        monkeypatch.setattr(
            "backend.modules.memory.vector_store.EmbeddingService", unexpected_embedder
        )
        monkeypatch.setattr(
            "backend.modules.memory.service.delete_native_registry_rows",
            AsyncMock(side_effect=RuntimeError("local cleanup failed")),
        )
        service = MemoryService(db, replace(existing.config, provider="postgres"))
        await service.forget(user_id="user-1", memory_id="native:one", reason="forget")
    async with review_database() as db:
        row = await db.get(MemoryRegistry, "one")
        assert row.status == "delete_pending" and row.purge_after is not None


@pytest.mark.asyncio
async def test_lost_commit_ack_never_purges_adopted_memory(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        commit = db.commit

        async def lost_ack():
            adopted = await db.scalar(sa.select(MemoryRegistry.status)) == "active"
            await commit()
            if adopted:
                raise ConnectionError("lost commit acknowledgement")

        monkeypatch.setattr(db, "commit", lost_ack)
        result = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="A durable direct fact.",
            memory_level="user",
            memory_type="fact",
        )
        assert not result.accepted
        assert await db.scalar(sa.select(MemoryRegistry.status)) == "active"
        assert await db.scalar(sa.select(MemoryProviderPurgeTarget.external_memory_id)) is None


@pytest.mark.asyncio
async def test_direct_remote_finalize_failure_enqueues_known_purge(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        service.registry_repo.finalize_staged_registry = AsyncMock(
            side_effect=RuntimeError("database unavailable")
        )

        result = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="A durable direct fact.",
            memory_level="user",
            memory_type="fact",
        )

        assert result.accepted is False
        assert result.rejection_reason == "remote_write_uncertain"
        targets = (await db.scalars(sa.select(MemoryProviderPurgeTarget))).all()
        assert [row.external_memory_id for row in targets] == ["memory-1"]
        rows = (await db.scalars(sa.select(MemoryRegistry))).all()
        assert len(rows) == 1
        assert rows[0].status == "deleted"
        assert rows[0].proposal_content is None


@pytest.mark.asyncio
async def test_direct_remote_unknown_outcome_keeps_uncertain_operation(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        service.mem0.add = AsyncMock(side_effect=TimeoutError())

        result = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="A durable direct fact.",
            memory_level="user",
            memory_type="fact",
        )

        assert result.accepted is False
        assert result.rejection_reason == "remote_write_uncertain"
        rows = (await db.scalars(sa.select(MemoryRegistry))).all()
        assert len(rows) == 1
        assert rows[0].status == "approval_uncertain"
        assert rows[0].external_memory_id.startswith("operation:")
        again = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="A durable direct fact.",
            memory_level="user",
            memory_type="fact",
        )
        assert again.registry_id == result.registry_id == rows[0].id
        service.mem0.add.assert_awaited_once()
        assert (await db.scalars(sa.select(MemoryProviderPurgeTarget))).all() == []


@pytest.mark.asyncio
async def test_direct_remote_correction_uses_staged_operation(review_database, monkeypatch):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        created = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="A durable direct fact.",
            memory_level="user",
            memory_type="fact",
        )

        corrected = await service.correct(
            user_id="user-1",
            memory_id=created.memory_id,
            content="An updated direct fact.",
            reason="user correction",
        )

        assert corrected.accepted is True
        rows = (await db.scalars(sa.select(MemoryRegistry))).all()
        assert sorted(row.status for row in rows) == ["active", "corrected"]
        active = next(row for row in rows if row.status == "active")
        assert active.version == 2
        assert active.supersedes_external_id == created.memory_id
        assert (await db.scalars(sa.select(MemoryProviderPurgeTarget))).all() == []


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


@pytest.mark.asyncio
async def test_concurrent_remote_correction_with_different_content_creates_one_successor(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        created = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
        )

        async def correct_once(new_content: str):
            async with review_database() as other_db:
                other = service_for(other_db, monkeypatch, service.mem0)
                try:
                    result = await other.correct(
                        user_id="user-1",
                        memory_id=created.memory_id,
                        content=new_content,
                        reason="concurrent different content",
                        expected_version=1,
                    )
                    return result.accepted
                except HTTPException as error:
                    return error.status_code

        results = await asyncio.gather(
            correct_once("The user prefers detailed answers."),
            correct_once("The user prefers structured bullet points."),
        )
        assert sorted(str(item) for item in results) == ["409", "True"]
        async with review_database() as verify_db:
            rows = list((await verify_db.scalars(sa.select(MemoryRegistry))).all())
        assert len([row for row in rows if row.status == "active"]) == 1
        assert len([row for row in rows if row.supersedes_external_id == created.memory_id]) == 1
        assert (await db.scalars(sa.select(MemoryProviderPurgeTarget))).all() == []


@pytest.mark.asyncio
async def test_remote_correction_aborts_before_provider_write_when_predecessor_forgotten(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        created = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
        )
        calls_before = len(service.mem0.added)
        async with review_database() as other_db:
            other = service_for(other_db, monkeypatch, service.mem0)
            await other.forget(user_id="user-1", memory_id=created.memory_id, reason="forget")

        with pytest.raises(HTTPException) as error:
            await service.correct(
                user_id="user-1",
                memory_id=created.memory_id,
                content="The user prefers detailed answers.",
                reason="after forget",
            )
        assert error.value.status_code in {404, 409}
        assert len(service.mem0.added) == calls_before


@pytest.mark.asyncio
async def test_confirmation_deduplicates_exact_match_even_when_consolidation_disabled(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        service.config = replace(service.config, consolidation_enabled=False)
        existing = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
            consent_status="explicit",
        )
        proposal = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
            status="pending_confirmation",
            confidence=0.9,
        )
        added_before = len(service.mem0.added)

        confirmed = await MemoryReview(service).confirm("user-1", proposal.memory_id, 1)

        assert confirmed.registry_id == existing.registry_id
        assert len(service.mem0.added) == added_before
        proposal_row = await service.registry_repo.get_by_external_id(proposal.memory_id)
        assert proposal_row.status == "deleted"
        assert json.loads(proposal_row.provenance_json)["resolution"] == "duplicate"


@pytest.mark.asyncio
async def test_confirmation_does_not_reuse_implicit_record_when_consent_required(
    review_database, monkeypatch
):
    async with review_database() as db:
        service = service_for(db, monkeypatch)
        implicit = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
            consent_status="implicit",
        )
        service.config = replace(service.config, consent_required=True, consolidation_enabled=False)
        proposal = await service.remember(
            source="manual",
            user_id="user-1",
            agent_id="default",
            content="The user prefers concise answers.",
            memory_level="user",
            memory_type="fact",
            status="pending_confirmation",
            consent_status="explicit",
            confidence=0.9,
        )

        confirmed = await MemoryReview(service).confirm("user-1", proposal.memory_id, 1)

        assert confirmed.id != implicit.memory_id
        assert confirmed.metadata.consent_status == "explicit"
