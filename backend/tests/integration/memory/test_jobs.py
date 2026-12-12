import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.core.processing_policy import (
    PolicyViolation,
    ProcessingPolicy,
    current_policy,
    use_policy,
)
from backend.modules.memory import jobs
from backend.modules.memory.domain import (
    MemoryLevel,
    MemoryType,
    MemoryWriteResult,
    PermanentExtractionError,
)
from backend.modules.memory.jobs import (
    _claim_turn_extraction,
    _complete_turn_extraction,
    _ensure_terminal_outcome,
    _release_turn_extraction,
    _renew_turn_extraction,
    queue_turn_memory_extraction,
)
from fastapi import HTTPException
from redis.asyncio import Redis


class _ExtractionRedis:
    """Minimal Redis double implementing the Lua scripts used by extraction."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.expiries: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def eval(self, script: str, keys: int, *args) -> str | int:  # noqa: PLR0911
        if "return 'completed'" in script:
            lock_key, completion_key, token, ttl = args
            assert keys == 2
            if completion_key in self.values:
                return "completed"
            if lock_key in self.values:
                return "busy"
            self.values[lock_key] = token
            self.expiries[lock_key] = int(ttl)
            return "acquired"
        if "redis.call('expire'" in script:
            key, token, ttl = args
            assert keys == 1
            if self.values.get(key) != token:
                return 0
            self.expiries[key] = int(ttl)
            return 1
        if "redis.call('SET', KEYS[2]" in script:
            key, completion_key, token, ttl = args
            assert keys == 2
            if self.values.get(key) != token:
                return 0
            self.values[completion_key] = "1"
            self.expiries[completion_key] = int(ttl)
            self.values.pop(key, None)
            return 1
        if "redis.call('del'" in script:
            key, token = args
            assert keys == 1
            if self.values.get(key) != token:
                return 0
            self.values.pop(key, None)
            return 1
        raise AssertionError(f"Unexpected script: {script}")


@pytest.mark.asyncio
async def test_turn_extraction_claim_uses_a_short_renewable_lease() -> None:
    redis = _ExtractionRedis()

    status, lease = await _claim_turn_extraction(redis, "memory:complete:source-1")

    assert status == jobs._CLAIM_ACQUIRED
    assert lease is not None
    assert lease[0] == "memory:complete:source-1:lease"
    assert lease[1] != "1"
    assert redis.expiries[lease[0]] == jobs.TURN_EXTRACTION_LEASE_SECONDS


@pytest.mark.asyncio
async def test_completed_and_busy_deliveries_are_distinguished() -> None:
    complete = _ExtractionRedis()
    complete.values["memory:complete:source-1"] = "1"
    busy = _ExtractionRedis()
    busy.values["memory:complete:source-1:lease"] = "other-worker"

    assert await _claim_turn_extraction(complete, "memory:complete:source-1") == (
        jobs._CLAIM_COMPLETED,
        None,
    )
    assert await _claim_turn_extraction(busy, "memory:complete:source-1") == (
        jobs._CLAIM_BUSY,
        None,
    )


@pytest.mark.asyncio
async def test_expired_lease_can_be_reacquired_after_worker_crash() -> None:
    redis = _ExtractionRedis()
    status, lease = await _claim_turn_extraction(redis, "memory:complete:source-1")
    assert status == jobs._CLAIM_ACQUIRED and lease is not None

    # Simulate the lease holder crashing and the lease expiring.
    redis.values.pop(lease[0])

    status, reacquired = await _claim_turn_extraction(redis, "memory:complete:source-1")
    assert status == jobs._CLAIM_ACQUIRED
    assert reacquired is not None and reacquired[1] != lease[1]


@pytest.mark.asyncio
async def test_renew_and_release_are_token_fenced() -> None:
    redis = _ExtractionRedis()
    lease = ("lease", "owner")
    redis.values["lease"] = "owner"

    assert await _renew_turn_extraction(redis, lease) is True
    assert redis.expiries["lease"] == jobs.TURN_EXTRACTION_LEASE_SECONDS

    redis.values["lease"] = "new-owner"
    assert await _renew_turn_extraction(redis, lease) is False
    await _release_turn_extraction(redis, lease)
    assert redis.values["lease"] == "new-owner"


@pytest.mark.asyncio
async def test_completion_is_fenced_to_the_current_lease_owner() -> None:
    redis = _ExtractionRedis()
    redis.values["lease"] = "new-owner"

    assert await _complete_turn_extraction(redis, ("lease", "old-owner"), "complete") is False
    assert "complete" not in redis.values

    redis.values["lease"] = "owner"
    assert await _complete_turn_extraction(redis, ("lease", "owner"), "complete") is True
    assert redis.values["complete"] == "1"
    assert "lease" not in redis.values


@pytest.mark.asyncio
async def test_live_redis_lease_takeover_and_duplicate_dispatch():
    url = os.environ.get("MEMORY_EXTRACTION_TEST_REDIS_URL")
    if not url:
        pytest.skip("Requires a disposable Redis instance")
    key = f"memory:test:{uuid4()}"
    async with Redis.from_url(url) as redis:
        claims = await asyncio.gather(*(_claim_turn_extraction(redis, key) for _ in range(2)))
        assert sorted(status for status, _ in claims) == ["acquired", "busy"]
        old = next(lease for _, lease in claims if lease)
        assert await _renew_turn_extraction(redis, old)
        await redis.pexpire(old[0], 0)
        status, new = await _claim_turn_extraction(redis, key)
        assert status == "acquired" and new is not None
        assert not await _renew_turn_extraction(redis, old)
        assert not await _complete_turn_extraction(redis, old, key)
        await _release_turn_extraction(redis, old)
        assert await _complete_turn_extraction(redis, new, key)
        assert await _claim_turn_extraction(redis, key) == ("completed", None)
        await redis.delete(key)


@pytest.mark.asyncio
async def test_claim_fails_closed_when_redis_unavailable() -> None:
    class _Unavailable:
        async def eval(self, *_args):
            raise ConnectionError("redis down")

    with pytest.raises(RuntimeError, match="claim unavailable"):
        await _claim_turn_extraction(_Unavailable(), "memory:complete:source-1")


@pytest.mark.parametrize(
    "reason",
    [
        "mem0_unavailable",
        "mem0_empty_response",
        "embedding_unavailable",
        "native_write_failed",
    ],
)
def test_transient_write_failure_does_not_count_as_completed_extraction(reason: str) -> None:
    result = MemoryWriteResult(
        memory_id="",
        memory_level=MemoryLevel.USER,
        memory_type=MemoryType.PREFERENCE,
        accepted=False,
        rejection_reason=reason,
    )
    with pytest.raises(RuntimeError, match="retryable write failures"):
        _ensure_terminal_outcome([result])


@pytest.mark.parametrize(
    "result",
    [
        MemoryWriteResult("registry:proposal-1", MemoryLevel.USER, MemoryType.PREFERENCE, True),
        MemoryWriteResult(
            "",
            MemoryLevel.USER,
            MemoryType.PREFERENCE,
            False,
            rejection_reason="sensitive_information",
        ),
    ],
)
def test_terminal_write_outcome_counts_as_completed_extraction(
    result: MemoryWriteResult,
) -> None:
    _ensure_terminal_outcome([result])


_SOURCE = {"content": "I prefer FastAPI.", "revision": "revision-1"}


def _stub_worker(monkeypatch, results, source=_SOURCE):
    redis = _ExtractionRedis()
    service = SimpleNamespace(
        process_turn_memories=AsyncMock(return_value=results),
        source_repo=SimpleNamespace(resolve_source=AsyncMock(return_value=source)),
        registry_repo=SimpleNamespace(claim_extraction=AsyncMock(return_value=True)),
    )

    class _Session:
        async def __aenter__(self):
            return SimpleNamespace(commit=AsyncMock())

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(jobs, "get_redis_client", lambda: redis)
    monkeypatch.setattr(jobs, "run_async_in_sync_context", asyncio.run)
    monkeypatch.setattr("backend.core.db.session.SessionLocal", _Session)
    monkeypatch.setattr("backend.modules.memory.service.MemoryService", lambda _db: service)
    return redis, service


def _run_extraction_worker(  # noqa: PLR0913 - test payload builder
    monkeypatch: pytest.MonkeyPatch,
    results: list[MemoryWriteResult],
    *,
    source: dict | None = _SOURCE,
    source_revision: str | None = "revision-1",
    source_kind: str | None = None,
    source_item_id: str | None = None,
    legacy_user_message: str | None = None,
) -> tuple[list[BaseException], dict[str, str], SimpleNamespace, _ExtractionRedis]:
    redis, service = _stub_worker(monkeypatch, results, source)

    errors: list[BaseException] = []
    try:
        jobs.extract_turn_memories_sync(
            user_id="user-1",
            agent_id="default",
            run_id="run-1",
            project_id=None,
            source_message_id="message-1",
            source_revision=source_revision,
            source_kind=source_kind,
            source_item_id=source_item_id,
            user_message=legacy_user_message,
        )
    except Exception as exc:
        errors.append(exc)
    return errors, redis.values, service, redis


_TASK_PAYLOAD = {
    "user_id": "user-1",
    "agent_id": "default",
    "run_id": "run-1",
    "project_id": None,
    "source_message_id": "message-1",
    "source_revision": "revision-1",
}


def _key(kind=None, item=None, revision="revision-1"):
    return jobs._completion_key(
        "user-1", "default", "run-1", None, kind, "message-1", item, revision
    )


@pytest.fixture
def extraction_task(monkeypatch):
    cache = pytest.importorskip("celery.backends.cache")
    from backend.workers.tasks import extract_turn_memories_task  # noqa: PLC0415

    monkeypatch.setattr(
        extract_turn_memories_task,
        "_backend",
        cache.CacheBackend(app=extract_turn_memories_task.app, backend="memory"),
    )
    return extract_turn_memories_task


def test_celery_retries_partial_native_failure_then_marks_success(monkeypatch, extraction_task):
    redis, service = _stub_worker(monkeypatch, [])
    accepted = MemoryWriteResult("proposal:one", MemoryLevel.USER, MemoryType.PREFERENCE, True)
    failed = MemoryWriteResult("", MemoryLevel.USER, MemoryType.FACT, False, "native_write_failed")
    key = _key()

    async def process(**_kwargs):
        assert key not in redis.values
        if service.process_turn_memories.await_count == 1:
            return [accepted, failed]
        return [accepted, MemoryWriteResult("native:two", MemoryLevel.USER, MemoryType.FACT, True)]

    service.process_turn_memories.side_effect = process
    assert extraction_task.apply(kwargs=_TASK_PAYLOAD).successful()
    assert service.process_turn_memories.await_count == 2
    assert redis.values == {key: "1"}


@pytest.mark.parametrize(
    "error",
    [
        PolicyViolation("extract", ProcessingPolicy.LOCAL_ONLY),
        HTTPException(status_code=403),
        PermanentExtractionError("local_provider"),
    ],
)
def test_celery_does_not_retry_permanent_extraction_failure(monkeypatch, extraction_task, error):
    redis, service = _stub_worker(monkeypatch, [])
    service.process_turn_memories.side_effect = error
    assert extraction_task.apply(kwargs=_TASK_PAYLOAD, throw=False).failed()
    assert service.process_turn_memories.await_count == 1
    assert not redis.values


@pytest.mark.parametrize("reason", ["embedding_unavailable", "native_write_failed"])
def test_worker_does_not_mark_transient_native_failure_complete(
    monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    completion_key = _key()
    result = MemoryWriteResult(
        memory_id="",
        memory_level=MemoryLevel.USER,
        memory_type=MemoryType.PREFERENCE,
        accepted=False,
        rejection_reason=reason,
    )

    errors, values, _service, _redis = _run_extraction_worker(monkeypatch, [result])

    assert errors and "retryable write failures" in str(errors[0])
    assert completion_key not in values


def test_worker_marks_genuine_terminal_outcome_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors, values, _service, _redis = _run_extraction_worker(monkeypatch, [])

    assert errors == []
    assert values[_key()] == "1"


def test_worker_resolves_canonical_source_and_ignores_legacy_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors, values, service, _redis = _run_extraction_worker(
        monkeypatch,
        [],
        source_revision=None,
        legacy_user_message="tampered payload text",
    )

    assert errors == []
    service.process_turn_memories.assert_not_awaited()
    assert not values


def test_legacy_extraction_requires_matching_user_evidence(monkeypatch):
    errors, values, service, _redis = _run_extraction_worker(
        monkeypatch,
        [],
        source_revision=None,
        legacy_user_message=_SOURCE["content"],
    )
    assert not errors and len(values) == 1
    service.process_turn_memories.assert_awaited_once()
    errors, values, service, _redis = _run_extraction_worker(monkeypatch, [], source_revision=None)
    assert isinstance(errors[0], PermanentExtractionError) and not values
    service.process_turn_memories.assert_not_awaited()


def test_worker_passes_resolved_source_to_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors, _values, service, _redis = _run_extraction_worker(monkeypatch, [])

    assert errors == []
    service.source_repo.resolve_source.assert_awaited_once()
    service.process_turn_memories.assert_awaited_once()
    kwargs = service.process_turn_memories.await_args.kwargs
    assert kwargs["user_message"] == _SOURCE["content"]
    assert kwargs["assistant_message"] == ""
    assert kwargs["source_revision"] == _SOURCE["revision"]


def test_worker_dispatches_explicit_source_kind_and_item_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = {
        "content": "Confirmed decision [d]: Adopt PostgreSQL.",
        "revision": "meeting-revision",
        "kind": "meeting",
        "source_item_id": "d",
    }
    errors, values, service, _redis = _run_extraction_worker(
        monkeypatch,
        [],
        source=source,
        source_revision="meeting-revision",
        source_kind="meeting",
        source_item_id="d",
    )

    assert errors == []
    resolve_kwargs = service.source_repo.resolve_source.await_args.kwargs
    assert resolve_kwargs["source_kind"] == "meeting"
    assert resolve_kwargs["source_item_id"] == "d"
    process_kwargs = service.process_turn_memories.await_args.kwargs
    assert process_kwargs["source_kind"] == "meeting"
    assert process_kwargs["source_item_id"] == "d"
    assert values[_key("meeting", "d", "meeting-revision")] == "1"


def test_worker_skips_deleted_or_redacted_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors, values, service, _redis = _run_extraction_worker(monkeypatch, [], source=None)

    assert errors == []
    service.process_turn_memories.assert_not_awaited()
    assert values[_key()] == "1"


def test_worker_skips_stale_source_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors, values, service, _redis = _run_extraction_worker(
        monkeypatch,
        [],
        source_revision="old-revision",
    )

    assert errors == []
    service.process_turn_memories.assert_not_awaited()
    assert values[_key(revision="old-revision")] == "1"


def test_busy_worker_does_not_report_success(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = _ExtractionRedis()
    redis.values[f"{_key()}:lease"] = "other-worker"

    class _Session:
        async def __aenter__(self):
            raise AssertionError("Busy delivery must not open a database session")

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(jobs, "get_redis_client", lambda: redis)
    monkeypatch.setattr(jobs, "run_async_in_sync_context", asyncio.run)
    monkeypatch.setattr("backend.core.db.session.SessionLocal", _Session)

    with pytest.raises(RuntimeError, match="busy"):
        jobs.extract_turn_memories_sync(**_TASK_PAYLOAD)
    assert _key() not in redis.values


def test_stale_worker_cannot_complete_a_new_lease_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = _ExtractionRedis()
    completion_key = _key()
    lease_key = f"{completion_key}:lease"

    async def lose_lease(**_kwargs):
        # Simulate lease expiry and takeover while the old worker is still busy.
        redis.values[lease_key] = "new-owner"
        return dict(_SOURCE)

    service = SimpleNamespace(
        process_turn_memories=AsyncMock(return_value=[]),
        source_repo=SimpleNamespace(resolve_source=lose_lease),
        registry_repo=SimpleNamespace(claim_extraction=AsyncMock(return_value=True)),
    )

    class _Session:
        async def __aenter__(self):
            return SimpleNamespace(commit=AsyncMock())

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(jobs, "get_redis_client", lambda: redis)
    monkeypatch.setattr(jobs, "run_async_in_sync_context", asyncio.run)
    monkeypatch.setattr("backend.core.db.session.SessionLocal", _Session)
    monkeypatch.setattr("backend.modules.memory.service.MemoryService", lambda _db: service)

    with pytest.raises(RuntimeError, match="completion fenced"):
        jobs.extract_turn_memories_sync(**_TASK_PAYLOAD)

    assert completion_key not in redis.values
    assert redis.values[lease_key] == "new-owner"


@pytest.mark.asyncio
async def test_secret_turn_is_not_sent_to_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(_: str):
        raise AssertionError("Celery task must not be resolved")

    monkeypatch.setattr(jobs, "resolve_celery_task", unexpected)
    await queue_turn_memory_extraction(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="password: secret123",
        assistant_message="Noted.",
        source_message_id="message-1",
    )


@pytest.mark.asyncio
async def test_queue_carries_ids_and_policy_without_raw_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatch = AsyncMock()
    monkeypatch.setattr(settings, "MEMORY_ENABLED", True)
    monkeypatch.setattr(jobs, "resolve_celery_task", lambda _: object())
    monkeypatch.setattr(jobs, "dispatch_background_job", dispatch)

    with use_policy(ProcessingPolicy.LOCAL_ONLY):
        await queue_turn_memory_extraction(
            user_id="user-1",
            agent_id="default",
            run_id=None,
            project_id=None,
            source_message_id="meeting-1",
            source_revision="revision-1",
            source_kind="meeting",
            source_item_id="decision-1",
            user_message="I prefer FastAPI.",
            assistant_message="Noted.",
        )

    kwargs = dispatch.await_args.kwargs["kwargs"]
    assert kwargs["processing_policy"] == "local_only"
    assert kwargs["source_revision"] == "revision-1"
    assert kwargs["source_kind"] == "meeting"
    assert kwargs["source_item_id"] == "decision-1"
    assert kwargs["run_id"] is None
    assert "user_message" not in kwargs
    assert "assistant_message" not in kwargs


def test_tighter_current_policy_overrides_enqueue_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "PROCESSING_POLICY", "local_only")

    with use_policy(ProcessingPolicy.CLOUD_ALLOWED):
        assert current_policy() is ProcessingPolicy.LOCAL_ONLY
