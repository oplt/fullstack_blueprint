"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.config import settings
from backend.modules.speech import jobs


@pytest.mark.asyncio
async def test_dispatch_uses_keyword_contract(monkeypatch):
    monkeypatch.setattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    sentinel = object()
    dispatch = AsyncMock(return_value="job-task")
    monkeypatch.setattr(jobs, "resolve_celery_task", lambda _name: sentinel)
    monkeypatch.setattr(jobs, "dispatch_background_job", dispatch)
    await jobs.queue_recording_transcription(recording_id="rec-1", user_id="user-1", job_id="job-1")
    dispatch.assert_awaited_once()
    kwargs = dispatch.await_args.kwargs
    assert kwargs["target"] is jobs.transcribe_recording_sync
    assert kwargs["kwargs"]["job_id"] == "job-1"
    assert kwargs["celery_kwargs"]["job_id"] == "job-1"
    assert kwargs["task_id"] == "job-1"
    assert kwargs["queue"] == settings.CELERY_SPEECH_TRANSCRIBE_QUEUE
