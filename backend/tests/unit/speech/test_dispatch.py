"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.config import settings
from backend.modules.speech import jobs
from backend.modules.speech.service import FinalizationPreparation, SpeechService


@pytest.mark.asyncio
async def test_dispatch_uses_keyword_contract(monkeypatch, caplog):
    monkeypatch.setattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    sentinel = object()
    dispatch = AsyncMock(return_value="job-task")
    monkeypatch.setattr(jobs, "resolve_celery_task", lambda _name: sentinel)
    monkeypatch.setattr(jobs, "dispatch_background_job", dispatch)
    with caplog.at_level(logging.INFO, logger=jobs.__name__):
        await jobs.queue_recording_transcription(
            recording_id="rec-1", user_id="user-1", job_id="job-1"
        )
    dispatch.assert_awaited_once()
    kwargs = dispatch.await_args.kwargs
    assert kwargs["target"] is jobs.transcribe_recording_sync
    assert kwargs["kwargs"]["job_id"] == "job-1"
    assert kwargs["celery_kwargs"]["job_id"] == "job-1"
    assert kwargs["task_id"] == "job-1"
    assert kwargs["queue"] == settings.CELERY_SPEECH_TRANSCRIBE_QUEUE
    assert [record.event for record in caplog.records if hasattr(record, "event")] == [
        "speech_job_dispatch_attempt",
        "speech_job_dispatched",
    ]


@pytest.mark.asyncio
async def test_failed_dispatch_records_retryable_state(monkeypatch, caplog):
    service = SpeechService.__new__(SpeechService)
    service.db = SimpleNamespace(commit=AsyncMock())
    service.repo = SimpleNamespace(record_dispatch_outcome=AsyncMock(return_value=True))
    dispatch = AsyncMock(side_effect=RuntimeError("broker unavailable"))
    monkeypatch.setattr(jobs, "queue_recording_transcription", dispatch)

    await service.dispatch_finalization(
        FinalizationPreparation("rec-1", "meeting", "job-1", True), user_id="user-1"
    )

    dispatch.assert_awaited_once_with(
        recording_id="rec-1",
        user_id="user-1",
        job_id="job-1",
        queue=settings.CELERY_SPEECH_MEETINGS_QUEUE,
    )
    service.repo.record_dispatch_outcome.assert_awaited_once_with("job-1", failed=True)
    service.db.commit.assert_awaited_once()
    assert any(
        getattr(record, "event", None) == "speech_job_dispatch_failed" for record in caplog.records
    )


@pytest.mark.asyncio
async def test_committed_finalization_logs_durable_stage_transitions(monkeypatch, caplog):
    service = SpeechService.__new__(SpeechService)
    service.db = SimpleNamespace(commit=AsyncMock())
    service.repo = SimpleNamespace(record_dispatch_outcome=AsyncMock(return_value=True))
    monkeypatch.setattr(jobs, "queue_recording_transcription", AsyncMock())

    with caplog.at_level(logging.INFO, logger="backend.modules.speech.service"):
        await service.dispatch_finalization(
            FinalizationPreparation("rec-1", "meeting", "job-1", True, True, True),
            user_id="user-1",
        )

    assert [record.event for record in caplog.records if hasattr(record, "event")] == [
        "recording_finalized",
        "speech_job_created",
    ]
