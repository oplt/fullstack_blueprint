from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from contextlib import suppress
from uuid import uuid4

from fastapi import HTTPException

from backend.core.cache import get_redis_client
from backend.core.config import settings
from backend.core.processing_policy import (
    ProcessingPolicy,
    current_policy,
    parse_policy,
    strictest,
    use_policy,
)
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.memory.domain import MemoryWriteResult, PermanentExtractionError
from backend.modules.memory.policies import contains_secret
from backend.workers.async_dispatch import (
    dispatch_background_job,
    resolve_celery_task,
    run_async_in_sync_context,
)

logger = logging.getLogger(__name__)

# Short, renewable lease so a crashed worker recovers quickly. The durable
# database (deterministic proposal identity and scoped dedup lock) remains the
# authority for idempotency; Redis only coordinates concurrent deliveries.
TURN_EXTRACTION_LEASE_SECONDS = 60
_TURN_EXTRACTION_RENEW_SECONDS = 20
_TURN_EXTRACTION_COMPLETION_SECONDS = 30 * 24 * 60 * 60

_CLAIM_COMPLETED = "completed"
_CLAIM_BUSY = "busy"
_CLAIM_ACQUIRED = "acquired"

_CLAIM_SCRIPT = """
if redis.call('GET', KEYS[2]) then return 'completed' end
if redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2], 'NX') then return 'acquired' end
return 'busy'
"""
_RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""
_COMPLETE_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[2], '1', 'EX', ARGV[2])
redis.call('DEL', KEYS[1])
return 1
"""
_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


def _decode(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _completion_key(*identity: str | None) -> str:
    digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return f"memory:turn-extraction:complete:{digest}"


async def _claim_turn_extraction(
    redis_client, completion_key: str
) -> tuple[str, tuple[str, str] | None]:
    """Atomically distinguish completed, busy and claimed deliveries."""
    lock_key = f"{completion_key}:lease"
    token = str(uuid4())
    try:
        status = _decode(
            await redis_client.eval(
                _CLAIM_SCRIPT,
                2,
                lock_key,
                completion_key,
                token,
                TURN_EXTRACTION_LEASE_SECONDS,
            )
        )
    except Exception as exc:
        logger.warning("Memory extraction idempotency cache unavailable", exc_info=True)
        raise RuntimeError("Memory extraction claim unavailable") from exc
    if status == _CLAIM_ACQUIRED:
        return _CLAIM_ACQUIRED, (lock_key, token)
    if status == _CLAIM_COMPLETED:
        return _CLAIM_COMPLETED, None
    return _CLAIM_BUSY, None


async def _renew_turn_extraction(redis_client, lease: tuple[str, str] | None) -> bool:
    if lease is None:
        return False
    key, token = lease
    renewed = await redis_client.eval(
        _RENEW_SCRIPT,
        1,
        key,
        token,
        TURN_EXTRACTION_LEASE_SECONDS,
    )
    return bool(int(renewed))


async def _complete_turn_extraction(
    redis_client, lease: tuple[str, str] | None, completion_key: str
) -> bool:
    """Token-fence completion so an expired worker cannot complete a new owner."""
    if lease is None:
        return False
    key, token = lease
    completed = await redis_client.eval(
        _COMPLETE_SCRIPT,
        2,
        key,
        completion_key,
        token,
        _TURN_EXTRACTION_COMPLETION_SECONDS,
    )
    return bool(int(completed))


async def _lease_heartbeat(
    redis_client, lease: tuple[str, str] | None, stop: asyncio.Event
) -> None:
    while lease is not None and not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=_TURN_EXTRACTION_RENEW_SECONDS)
            return
        except TimeoutError:
            pass
        try:
            if not await _renew_turn_extraction(redis_client, lease):
                logger.warning("Memory extraction lease lost; completion will be fenced")
                return
        except Exception:
            logger.warning("Memory extraction lease renewal failed", exc_info=True)
            return


async def _release_turn_extraction(redis_client, lease: tuple[str, str] | None) -> None:
    if lease is None:
        return
    key, token = lease
    await redis_client.eval(_RELEASE_SCRIPT, 1, key, token)


def _ensure_terminal_outcome(results: list[MemoryWriteResult]) -> None:
    transient = {
        "mem0_unavailable",
        "mem0_empty_response",
        "embedding_unavailable",
        "native_write_failed",
    }
    if any(not result.accepted and result.rejection_reason in transient for result in results):
        raise RuntimeError("Memory extraction has retryable write failures")
    if any(not r.accepted and r.rejection_reason == "embedding_rejected" for r in results):
        raise PermanentExtractionError("Native embedding rejected")


def extract_turn_memories_sync(  # noqa: C901, PLR0913, PLR0915 - stable Celery payload
    *,
    user_id: str,
    agent_id: str,
    run_id: str | None,
    project_id: str | None,
    source_message_id: str,
    source_revision: str | None = None,
    source_kind: str | None = None,
    source_item_id: str | None = None,
    organization_id: str | None = None,
    processing_policy: str | None = None,
    user_message: str | None = None,
    assistant_message: str | None = None,
) -> None:
    """Resolve the canonical source by ID; legacy text is only a fallback check.

    Raw conversation text is deliberately absent from new queue payloads. Older
    tasks may still carry text during deployment, but it is validated against the
    durable source instead of being trusted or replayed.
    """
    legacy_payload = user_message is not None or assistant_message is not None
    if not source_revision and user_message is None:
        raise PermanentExtractionError("Missing extraction source revision")
    del assistant_message  # Assistant output is never needed for extraction.
    if legacy_payload:
        logger.warning(
            "Legacy memory extraction payload carries raw text; validating against source"
        )
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker-only import
    from backend.modules.memory.service import MemoryService  # noqa: PLC0415 - worker-only import

    async def _run() -> None:
        completion_key = _completion_key(
            user_id,
            agent_id,
            run_id,
            project_id,
            source_kind,
            source_message_id,
            source_item_id,
            source_revision,
        )
        redis_client = get_redis_client()
        status, lease = await _claim_turn_extraction(redis_client, completion_key)
        if status == _CLAIM_COMPLETED:
            logger.info("Memory extraction already completed source_message=%s", source_message_id)
            return
        if status == _CLAIM_BUSY:
            raise RuntimeError("Memory extraction is busy")

        stop = asyncio.Event()
        heartbeat = asyncio.create_task(_lease_heartbeat(redis_client, lease, stop))
        try:
            async with SessionLocal() as db:
                service = MemoryService(db)
                source = await service.source_repo.resolve_source(
                    user_id=user_id,
                    message_id=source_message_id,
                    project_id=project_id,
                    run_id=run_id,
                    agent_id=agent_id,
                    source_kind=source_kind,
                    source_item_id=source_item_id,
                )
                if source is None:
                    logger.info("Memory source unavailable source_message=%s", source_message_id)
                elif source_revision and source["revision"] != source_revision:
                    logger.info(
                        "Memory source revision changed source_message=%s", source_message_id
                    )
                elif user_message is not None and source["content"] != user_message:
                    logger.info(
                        "Legacy memory payload mismatch source_message=%s", source_message_id
                    )
                    return
                elif await service.registry_repo.claim_extraction(
                    user_id,
                    source.get("kind") or source_kind or "chat",
                    source.get("source_ref") or source_message_id,
                    source["revision"],
                ):
                    snapshot = parse_policy(processing_policy)
                    organization_policy = await resolve_for_organization(db, organization_id)
                    policy = strictest(
                        snapshot or ProcessingPolicy.LOCAL_ONLY,
                        organization_policy,
                        current_policy(),
                    )
                    with use_policy(policy):
                        results = await service.process_turn_memories(
                            user_id=user_id,
                            agent_id=agent_id,
                            run_id=run_id,
                            project_id=project_id,
                            user_message=source["content"],
                            assistant_message="",
                            source_message_id=source_message_id,
                            source_revision=source["revision"],
                            source_kind=source.get("kind") or source_kind,
                            source_item_id=source.get("source_item_id") or source_item_id,
                            organization_id=organization_id,
                            commit=False,
                        )
                    _ensure_terminal_outcome(results)
                    await db.commit()
            if not await _complete_turn_extraction(redis_client, lease, completion_key):
                raise RuntimeError("Memory extraction completion fenced")
        finally:
            stop.set()
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
            if lease is not None:
                try:
                    await _release_turn_extraction(redis_client, lease)
                except Exception:
                    logger.warning("Memory extraction lease cleanup failed", exc_info=True)

    try:
        run_async_in_sync_context(_run())
    except HTTPException as exc:
        if exc.status_code in {403, 422}:
            raise PermanentExtractionError("Memory extraction scope rejected") from None
        raise


async def queue_turn_memory_extraction(**payload: str | None) -> None:
    raw_user_message = payload.get("user_message")
    raw_assistant_message = payload.get("assistant_message")
    if not settings.MEMORY_ENABLED:
        return
    if settings.MEMORY_CONSENT_REQUIRED:
        return
    if raw_user_message is not None and contains_secret(str(raw_user_message)):
        return
    if raw_assistant_message is not None and contains_secret(str(raw_assistant_message)):
        return
    if not payload.get("source_revision"):
        raise ValueError("A source revision is required to queue extraction")
    celery_task = resolve_celery_task("extract_turn_memories_task")

    # IDs and policy only: the worker resolves and re-authorizes the canonical
    # source before extraction. Raw message text never enters the queue payload.
    kwargs = {
        "user_id": str(payload["user_id"]),
        "agent_id": str(payload["agent_id"]),
        "run_id": str(payload["run_id"]) if payload.get("run_id") else None,
        "project_id": payload.get("project_id"),
        "source_message_id": str(payload["source_message_id"]),
        "source_revision": payload.get("source_revision"),
        "source_kind": payload.get("source_kind"),
        "source_item_id": payload.get("source_item_id"),
        "organization_id": payload.get("organization_id"),
        "processing_policy": current_policy().value,
    }
    await dispatch_background_job(
        target=extract_turn_memories_sync,
        kwargs=kwargs,
        celery_task=celery_task,
        celery_kwargs=kwargs,
        queue=settings.CELERY_TASK_DEFAULT_QUEUE,
        job_name="memory-extraction",
        task_id=f"memory-extraction:{kwargs['source_message_id']}:{kwargs['source_revision']}",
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
        await lifecycle.reconcile_uncertain(limit=limit)
        await lifecycle.redact_stale_tombstones(limit=limit)
        await lifecycle.invalidate_revoked_sources(limit=limit)
        await lifecycle.invalidate_active_revoked_sources(limit=limit)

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
