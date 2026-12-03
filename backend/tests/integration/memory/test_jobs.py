from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy, use_policy
from backend.modules.memory import jobs
from backend.modules.memory.domain import MemoryLevel, MemoryType, MemoryWriteResult
from backend.modules.memory.jobs import (
    _claim_turn_extraction,
    _ensure_terminal_outcome,
    _release_turn_extraction,
    queue_turn_memory_extraction,
)


class _FakeRedis:
    def __init__(self, *, complete: bool = False, claimed: bool = True) -> None:
        self.complete = complete
        self.claimed = claimed
        self.calls: list[tuple] = []

    async def get(self, key: str):
        self.calls.append(("get", key))
        return "1" if self.complete else None

    async def set(self, key: str, value: str, *, ex: int, nx: bool):
        self.calls.append(("set", key, value, ex, nx))
        return self.claimed


@pytest.mark.asyncio
async def test_turn_extraction_claim_uses_a_lease_for_duplicate_jobs() -> None:
    redis = _FakeRedis()

    claimed, lease_key = await _claim_turn_extraction(redis, "memory:complete:source-1")

    assert claimed is True
    assert lease_key is not None
    assert lease_key[0] == "memory:complete:source-1:lease"
    assert lease_key[1] != "1"
    assert redis.calls[1][3] == 15 * 60
    assert redis.calls[1][4] is True


@pytest.mark.asyncio
async def test_completed_or_concurrent_turn_extraction_is_skipped() -> None:
    complete = _FakeRedis(complete=True)
    duplicate = _FakeRedis(claimed=False)

    assert await _claim_turn_extraction(complete, "memory:complete:source-1") == (False, None)
    assert await _claim_turn_extraction(duplicate, "memory:complete:source-1") == (False, None)


@pytest.mark.asyncio
async def test_release_uses_compare_and_delete_token() -> None:
    class _Redis:
        def __init__(self) -> None:
            self.value = "new-owner"

        async def eval(self, script: str, keys: int, key: str, token: str) -> int:
            assert "redis.call('get', KEYS[1]) == ARGV[1]" in script
            assert keys == 1
            assert key == "lease"
            if self.value == token:
                self.value = None
                return 1
            return 0

    redis = _Redis()
    await _release_turn_extraction(redis, ("lease", "old-owner"))
    assert redis.value == "new-owner"


@pytest.mark.asyncio
async def test_claim_fails_closed_when_redis_unavailable() -> None:
    class _Unavailable:
        async def get(self, _key: str) -> None:
            raise ConnectionError("redis down")

    with pytest.raises(RuntimeError, match="claim unavailable"):
        await _claim_turn_extraction(_Unavailable(), "memory:complete:source-1")


def test_transient_write_failure_does_not_count_as_completed_extraction() -> None:
    result = MemoryWriteResult(
        memory_id="",
        memory_level=MemoryLevel.USER,
        memory_type=MemoryType.PREFERENCE,
        accepted=False,
        rejection_reason="mem0_unavailable",
    )
    with pytest.raises(RuntimeError, match="retryable write failures"):
        _ensure_terminal_outcome([result])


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
async def test_queue_carries_resolved_processing_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    dispatch = AsyncMock()
    monkeypatch.setattr(jobs, "resolve_celery_task", lambda _: object())
    monkeypatch.setattr(jobs, "dispatch_background_job", dispatch)

    with use_policy(ProcessingPolicy.LOCAL_ONLY):
        await queue_turn_memory_extraction(
            user_id="user-1",
            agent_id="default",
            run_id="run-1",
            project_id=None,
            user_message="I prefer FastAPI.",
            assistant_message="Noted.",
            source_message_id="message-1",
        )

    assert dispatch.await_args.kwargs["kwargs"]["processing_policy"] == "local_only"
