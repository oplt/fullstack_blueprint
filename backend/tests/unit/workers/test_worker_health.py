"""Queue-aware worker health is based on live heartbeats, not broker ping."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from backend.core.observability import health, worker_health
from backend.workers import logging_hooks


@pytest.mark.asyncio
async def test_worker_queue_snapshot_ignores_expired_and_legacy_heartbeats(monkeypatch):
    values = {
        "ga:worker:health:current": json.dumps(
            {"seen_at": "2026-01-01T00:00:00Z", "queues": ["speech-meetings", "default"]}
        ),
        "ga:worker:health:legacy": "2026-01-01T00:00:00Z",
    }

    class RedisStub:
        async def scan_iter(self, *, match):
            assert match == "ga:worker:health:*"
            for key in (*values, "ga:worker:health:expired"):
                yield key

        async def get(self, key):
            return values.get(key)

    monkeypatch.setattr(worker_health, "get_redis_client", RedisStub)

    count, queues = await worker_health.worker_queue_snapshot()

    assert count == 2
    assert queues == {"speech-meetings", "default"}


def test_worker_ready_records_consumed_queues_and_child_shutdown_keeps_health(monkeypatch):
    ready = Mock()
    stopped = Mock()
    close = Mock()
    monkeypatch.setattr(worker_health, "mark_worker_ready", ready)
    monkeypatch.setattr(worker_health, "mark_worker_stopped", stopped)
    monkeypatch.setattr("backend.workers.async_dispatch.shutdown_background_runtime", close)
    consumer = SimpleNamespace(
        hostname="celery@test",
        task_consumer=SimpleNamespace(queues=[SimpleNamespace(name="speech-meetings")]),
    )

    logging_hooks.configure_worker_logging(sender=consumer)
    logging_hooks.close_worker_runtime()

    ready.assert_called_once_with(hostname="celery@test", queues=("speech-meetings",))
    stopped.assert_not_called()
    logging_hooks.clear_worker_health()
    stopped.assert_called_once_with(hostname="celery@test")


@pytest.mark.asyncio
async def test_worker_health_degrades_when_meeting_queue_is_unserved(monkeypatch):
    monkeypatch.setattr(health.settings, "CELERY_TASK_ALWAYS_EAGER", False)
    monkeypatch.setattr(health.settings, "STT_ENABLED", True)
    snapshot = AsyncMock(return_value=(1, {"default"}))
    monkeypatch.setattr(health, "worker_queue_snapshot", snapshot)

    assert (await health.workers())["status"] == "degraded"
    snapshot.return_value = (
        1,
        {
            health.settings.CELERY_TASK_DEFAULT_QUEUE,
            health.settings.CELERY_EMAIL_QUEUE,
            health.settings.CELERY_MAINTENANCE_QUEUE,
            health.settings.CELERY_RAG_QUEUE,
            health.settings.CELERY_AI_BATCH_QUEUE,
            health.settings.CELERY_SPEECH_INTERACTIVE_QUEUE,
            health.settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
            health.settings.CELERY_SPEECH_MEETINGS_QUEUE,
        },
    )
    assert (await health.workers())["missing_queues"] == [
        health.settings.CELERY_MEETING_ANALYSIS_QUEUE
    ]
    snapshot.return_value = (
        2,
        {
            health.settings.CELERY_TASK_DEFAULT_QUEUE,
            health.settings.CELERY_EMAIL_QUEUE,
            health.settings.CELERY_MAINTENANCE_QUEUE,
            health.settings.CELERY_RAG_QUEUE,
            health.settings.CELERY_AI_BATCH_QUEUE,
            health.settings.CELERY_SPEECH_INTERACTIVE_QUEUE,
            health.settings.CELERY_SPEECH_TRANSCRIBE_QUEUE,
            health.settings.CELERY_SPEECH_MEETINGS_QUEUE,
            health.settings.CELERY_MEETING_ANALYSIS_QUEUE,
        },
    )
    assert (await health.workers())["status"] == "ok"
