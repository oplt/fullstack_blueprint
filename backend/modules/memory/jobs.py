from __future__ import annotations

import logging
from uuid import uuid4

from backend.core.cache import get_redis_client
from backend.core.config import settings
from backend.core.processing_policy import (
    ProcessingPolicy,
    current_policy,
    parse_policy,
    use_policy,
)
from backend.modules.memory.domain import MemoryWriteResult
from backend.modules.memory.policies import contains_secret
from backend.workers.async_dispatch import (
    dispatch_background_job,
    resolve_celery_task,
    run_async_in_sync_context,
)

logger = logging.getLogger(__name__)
_TURN_EXTRACTION_LEASE_SECONDS = 15 * 60


async def _claim_turn_extraction(
    redis_client, completion_key: str
) -> tuple[bool, tuple[str, str] | None]:
    """Claim one extraction while allowing crashed workers to recover by expiry."""
    try:
        if await redis_client.get(completion_key):
            return False, None
        lock_key = f"{completion_key}:lease"
        token = str(uuid4())
        claimed = await redis_client.set(
            lock_key,
            token,
            ex=_TURN_EXTRACTION_LEASE_SECONDS,
            nx=True,
        )
        return bool(claimed), (lock_key, token) if claimed else None
    except Exception as exc:
        logger.warning("Memory extraction idempotency cache unavailable", exc_info=True)
        raise RuntimeError("Memory extraction claim unavailable") from exc


async def _release_turn_extraction(redis_client, lease: tuple[str, str] | None) -> None:
    if lease is None:
        return
    key, token = lease
    await redis_client.eval(
        "if redis.call('get', KEYS[1]) == ARGV[1] then "
        "return redis.call('del', KEYS[1]) else return 0 end",
        1,
        key,
        token,
    )


def _ensure_terminal_outcome(results: list[MemoryWriteResult]) -> None:
    transient = {"mem0_unavailable", "mem0_empty_response"}
    if any(result.rejection_reason in transient for result in results):
        raise RuntimeError("Memory extraction has retryable write failures")


def extract_turn_memories_sync(  # noqa: PLR0913 - mirrors the stable Celery payload
    *,
    user_id: str,
    agent_id: str,
    run_id: str,
    project_id: str | None,
    user_message: str,
    assistant_message: str,
    source_message_id: str,
    processing_policy: str | None = None,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker-only import
    from backend.modules.memory.service import MemoryService  # noqa: PLC0415 - worker-only import

    async def _run() -> None:
        completion_key = f"memory:turn-extraction:complete:{user_id}:{source_message_id}"
        redis_client = get_redis_client()
        claimed, lease = await _claim_turn_extraction(redis_client, completion_key)
        if not claimed:
            logger.info("Memory extraction already claimed source_message=%s", source_message_id)
            return
        try:
            async with SessionLocal() as db:
                service = MemoryService(db)
                policy = parse_policy(processing_policy) or ProcessingPolicy.LOCAL_ONLY
                with use_policy(policy):
                    results = await service.process_turn_memories(
                        user_id=user_id,
                        agent_id=agent_id,
                        run_id=run_id,
                        project_id=project_id,
                        user_message=user_message,
                        assistant_message=assistant_message,
                        source_message_id=source_message_id,
                    )
                _ensure_terminal_outcome(results)
            try:
                await redis_client.set(completion_key, "1", ex=30 * 24 * 60 * 60)
            except Exception:
                logger.warning("Memory extraction completion cache unavailable", exc_info=True)
        finally:
            if lease is not None:
                try:
                    await _release_turn_extraction(redis_client, lease)
                except Exception:
                    logger.warning("Memory extraction lease cleanup failed", exc_info=True)

    run_async_in_sync_context(_run())


async def queue_turn_memory_extraction(**payload: str | None) -> None:
    if settings.MEMORY_CONSENT_REQUIRED or contains_secret(str(payload["user_message"])):
        return
    if contains_secret(str(payload["assistant_message"])):
        return
    celery_task = resolve_celery_task("extract_turn_memories_task")

    kwargs = {
        "user_id": str(payload["user_id"]),
        "agent_id": str(payload["agent_id"]),
        "run_id": str(payload["run_id"]),
        "project_id": payload.get("project_id"),
        "user_message": str(payload["user_message"]),
        "assistant_message": str(payload["assistant_message"]),
        "source_message_id": str(payload["source_message_id"]),
        "processing_policy": current_policy().value,
    }
    await dispatch_background_job(
        target=extract_turn_memories_sync,
        kwargs=kwargs,
        celery_task=celery_task,
        celery_kwargs=kwargs,
        queue=settings.CELERY_TASK_DEFAULT_QUEUE,
        job_name="memory-extraction",
    )
    logger.info("Queued memory extraction source_message=%s", kwargs["source_message_id"])


def enforce_memory_lifecycle_sync(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker-only import
    from backend.modules.memory.config import MemoryConfig  # noqa: PLC0415 - worker-only import
    from backend.modules.memory.lifecycle import MemoryLifecycle  # noqa: PLC0415 - worker-only import

    async def _run() -> None:
        lifecycle = MemoryLifecycle(SessionLocal, MemoryConfig.from_settings())
        await lifecycle.claim_due(limit=limit)
        await lifecycle.purge_due(limit=limit)

    run_async_in_sync_context(_run())


def reindex_native_memories_sync(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker-only import
    from backend.modules.memory.config import MemoryConfig  # noqa: PLC0415 - worker-only import
    from backend.modules.memory.native_reindex import NativeMemoryReindexer  # noqa: PLC0415

    config = MemoryConfig.from_settings()
    if config.provider_kind != "postgres":
        return

    async def _run() -> None:
        await NativeMemoryReindexer(SessionLocal, config).run(
            apply=True, limit=limit, missing_only=True
        )

    run_async_in_sync_context(_run())
