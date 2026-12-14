"""Recovery dispatch must retain recording mode and ignore deleted recordings."""

import asyncio
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.api import lifecycle
from backend.core.config import settings
from backend.core.db import session
from backend.modules.speech import jobs as speech_jobs


class FakeSession:
    commit = AsyncMock()
    rollback = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc, _traceback):
        return None


def test_recovery_dispatch_skips_deleted_recording(monkeypatch) -> None:
    jobs = [
        SimpleNamespace(id="meeting-job", recording_id="meeting", user_id="user"),
        SimpleNamespace(id="deleted-job", recording_id="deleted", user_id="user"),
    ]
    repository = SimpleNamespace(
        fail_exhausted_jobs=AsyncMock(return_value=0),
        list_recoverable_jobs=AsyncMock(return_value=jobs),
        recording_modes_for_recovery=AsyncMock(return_value={"meeting": "meeting"}),
        record_dispatch_outcome=AsyncMock(return_value=True),
    )
    queue = AsyncMock()
    monkeypatch.setattr(session, "SessionLocal", FakeSession)
    monkeypatch.setattr(
        "backend.modules.speech.repository.SpeechRepository", lambda _db: repository
    )
    monkeypatch.setattr(speech_jobs, "queue_recording_transcription", queue)
    monkeypatch.setattr(speech_jobs, "run_async_in_sync_context", asyncio.run)

    speech_jobs.recover_speech_jobs_sync(limit=2)

    repository.recording_modes_for_recovery.assert_awaited_once_with({"meeting", "deleted"})
    queue.assert_awaited_once_with(
        recording_id="meeting",
        user_id="user",
        job_id="meeting-job",
        queue=settings.CELERY_SPEECH_MEETINGS_QUEUE,
    )
    repository.record_dispatch_outcome.assert_awaited_once_with("meeting-job", failed=False)


@pytest.mark.asyncio
async def test_eager_recovery_loop_runs_without_celery_worker(monkeypatch) -> None:
    recover = AsyncMock()
    monkeypatch.setattr(speech_jobs, "recover_speech_jobs", recover)
    monkeypatch.setattr(settings, "CELERY_SPEECH_RECOVERY_INTERVAL_SECONDS", 3600)
    task = asyncio.create_task(lifecycle._recover_eager_speech_jobs())
    try:
        await asyncio.sleep(0)
        recover.assert_awaited_once_with()
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
