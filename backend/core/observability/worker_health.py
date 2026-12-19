"""Worker heartbeat and queue metrics shared by HTTP and worker processes."""

from __future__ import annotations

import json
import socket
from datetime import UTC, datetime

import redis

from backend.core.cache import get_redis_client
from backend.core.config import Settings, settings

WORKER_HEALTH_PREFIX = "ga:worker:health:"
WORKER_HEALTH_TTL_SECONDS = 60


def missing_required_queues(queues: set[str], config: Settings = settings) -> list[str]:
    required = {
        config.CELERY_TASK_DEFAULT_QUEUE,
        config.CELERY_EMAIL_QUEUE,
        config.CELERY_MAINTENANCE_QUEUE,
        config.CELERY_AI_BATCH_QUEUE,
    }
    if config.RAG_ENABLED or config.MEMORY_ENABLED:
        required.add(config.CELERY_RAG_QUEUE)
    if config.STT_ENABLED:
        required.add(config.CELERY_SPEECH_INTERACTIVE_QUEUE)
        required.add(config.CELERY_SPEECH_TRANSCRIBE_QUEUE)
        required.add(config.CELERY_SPEECH_MEETINGS_QUEUE)
        if config.MEETING_ANALYSIS_ENABLED:
            required.add(config.CELERY_MEETING_ANALYSIS_QUEUE)
    return sorted(required - queues)


def worker_health_key(hostname: str | None = None) -> str:
    return f"{WORKER_HEALTH_PREFIX}{hostname or socket.gethostname()}"


def mark_worker_ready(*, hostname: str | None = None, queues: tuple[str, ...] = ()) -> None:
    client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        client.set(
            worker_health_key(hostname),
            json.dumps({"seen_at": datetime.now(UTC).isoformat(), "queues": queues}),
            ex=WORKER_HEALTH_TTL_SECONDS,
        )
    finally:
        client.close()


def mark_worker_stopped(*, hostname: str | None = None) -> None:
    client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        client.delete(worker_health_key(hostname))
    finally:
        client.close()


async def healthy_worker_count() -> int:
    count = 0
    async for _ in get_redis_client().scan_iter(match=f"{WORKER_HEALTH_PREFIX}*"):
        count += 1
    return count


async def worker_queue_snapshot() -> tuple[int, set[str]]:
    client = get_redis_client()
    count = 0
    queues: set[str] = set()
    async for key in client.scan_iter(match=f"{WORKER_HEALTH_PREFIX}*"):
        payload = await client.get(key)
        if payload is None:
            continue
        count += 1
        try:
            value = json.loads(payload)
            queues.update(value.get("queues", ()))
        except (TypeError, ValueError, AttributeError):
            continue  # Older heartbeat values did not include queue names.
    return count, queues


async def queue_depths() -> dict[str, int]:
    queues = tuple(
        dict.fromkeys(
            (
                settings.CELERY_TASK_DEFAULT_QUEUE,
                settings.CELERY_EMAIL_QUEUE,
                settings.CELERY_MAINTENANCE_QUEUE,
                settings.CELERY_RAG_QUEUE,
                settings.CELERY_AI_BATCH_QUEUE,
                settings.CELERY_SPEECH_INTERACTIVE_QUEUE,
                settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
                settings.CELERY_SPEECH_MEETINGS_QUEUE,
                settings.CELERY_MEETING_ANALYSIS_QUEUE,
            )
        )
    )
    client = get_redis_client()
    pipeline = client.pipeline(transaction=False)
    for queue in queues:
        pipeline.llen(queue)
    results = await pipeline.execute()
    return {queue: int(depth) for queue, depth in zip(queues, results, strict=True)}
