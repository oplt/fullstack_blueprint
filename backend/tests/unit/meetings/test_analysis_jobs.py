"""Async meeting analysis run creation, deduplication and dispatch."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.meetings import indexing_jobs, jobs
from backend.modules.meetings import service as meetings_service
from backend.modules.meetings.models import MeetingAnalysisRun
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech.provider import SpeechError


def _meeting():
    now = datetime.now(UTC)
    return SimpleNamespace(
        id="meeting-1",
        user_id="user-1",
        organization_id=None,
        project_id=None,
        recording_id="rec-1",
        title="Sprint planning",
        status="processing",
        summary=None,
        metadata_json={},
        created_at=now,
        updated_at=now,
        started_at=now,
        deleted_at=None,
    )


def _transcript():
    return {
        "transcript_id": "transcript-1",
        "transcript_version": 2,
        "transcript_digest": "digest-1",
        "segments": [{"id": "seg-1", "start_ms": 0, "end_ms": 1000, "text": "We agreed."}],
    }


@pytest.mark.asyncio
async def test_transcript_index_event_is_versioned(monkeypatch):
    recorded = AsyncMock()
    monkeypatch.setattr(indexing_jobs, "record_event", recorded)

    await indexing_jobs.enqueue_transcript_indexing(
        object(), meeting_id="meeting-1", transcript_id="transcript-1", version=2
    )

    event = recorded.await_args.args[1]
    assert event.event_type == "meetings.transcript.index.v1"
    assert event.dedupe_key == "meeting-transcript-index:transcript-1:2"
    assert event.payload == {
        "meeting_id": "meeting-1",
        "transcript_id": "transcript-1",
        "version": 2,
    }


@pytest.mark.asyncio
async def test_queue_dispatches_to_the_meeting_analysis_queue(monkeypatch, caplog):
    dispatch = AsyncMock()
    monkeypatch.setattr(jobs, "dispatch_background_job", dispatch)
    monkeypatch.setattr(jobs, "resolve_celery_task", lambda _name: "task")
    with caplog.at_level("INFO", logger=jobs.__name__):
        await jobs.queue_meeting_analysis("run-1")
    assert dispatch.await_args.kwargs["queue"] == "meeting-analysis"
    assert dispatch.await_args.kwargs["kwargs"] == {"analysis_run_id": "run-1"}
    assert any(
        getattr(record, "event", None) == "meeting_analysis_queued" for record in caplog.records
    )


@pytest.mark.asyncio
async def test_existing_queued_run_is_reused_and_requeued(monkeypatch):
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    service._owned = AsyncMock(return_value=meeting)
    service.transcript = AsyncMock(return_value=_transcript())
    service.repo = AsyncMock()
    existing = MeetingAnalysisRun(
        id="run-existing",
        meeting_id=meeting.id,
        organization_id=None,
        transcript_id="transcript-1",
        transcript_version=2,
        transcript_digest="digest-1",
        analysis_key="key",
        status="queued",
        stage="queued",
        completed_chunks=0,
        total_chunks=1,
        prompt_version=1,
        attempts=0,
        fencing_token=0,
    )
    service.repo.get_analysis_run_by_key.return_value = existing
    enqueue = AsyncMock()
    monkeypatch.setattr(service, "_enqueue_analysis_run", enqueue)

    run = await service.create_analysis_run("meeting-1", "user-1")

    assert run is existing
    enqueue.assert_awaited_once_with("run-existing")
    service.repo.create_analysis_run.assert_not_awaited()


@pytest.mark.asyncio
async def test_transcript_finalized_without_meeting_does_nothing(monkeypatch):
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.get_by_recording.return_value = None
    create = AsyncMock()
    monkeypatch.setattr(service, "create_analysis_run", create)

    result = await service.handle_transcript_finalized(
        recording_id="rec-1", user_id="user-1", transcript_id="transcript-1"
    )

    assert result is None
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_old_event_for_chat_recording_does_not_create_analysis(monkeypatch):
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    service.repo.get_by_recording.return_value = _meeting()
    service.speech.get_recording = AsyncMock(
        return_value=SimpleNamespace(mode="chat", status="completed")
    )
    create = AsyncMock()
    monkeypatch.setattr(service, "create_analysis_run", create)
    assert (
        await service.handle_transcript_finalized(
            recording_id="rec-1", user_id="user-1", transcript_id="transcript-1"
        )
        is None
    )
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_finalization_race_keeps_outbox_event_retryable():
    service = MeetingsService(AsyncMock())
    service.repo = AsyncMock()
    meeting = _meeting()
    meeting.status = "recording"
    service.repo.get_by_recording.return_value = meeting
    service.speech.get_recording = AsyncMock(
        return_value=SimpleNamespace(mode="meeting", status="completed")
    )
    with pytest.raises(SpeechError, match="finalization"):
        await service.handle_transcript_finalized(
            recording_id="rec-1", user_id="user-1", transcript_id="transcript-1"
        )


@pytest.mark.asyncio
async def test_analysis_failure_keeps_transcript_and_sensitive_exception_out_of_logs(
    monkeypatch, caplog
):
    monkeypatch.setattr(
        meetings_service,
        "resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.LOCAL_ONLY),
    )
    monkeypatch.setattr(meetings_service, "AiModelGateway", lambda: None)
    model = SimpleNamespace(analyze=AsyncMock(side_effect=ValueError("private transcript words")))
    monkeypatch.setattr(meetings_service, "MeetingAnalysisService", lambda **_kwargs: model)
    service = MeetingsService(AsyncMock())
    meeting = _meeting()
    meeting.timezone = "UTC"
    transcript = _transcript()
    transcript["text"] = "private transcript words"
    service._owned = AsyncMock(return_value=meeting)
    service.transcript = AsyncMock(return_value=transcript)
    service.index_transcript = AsyncMock()
    service.speech.get_recording = AsyncMock(return_value=None)
    service._mark_analysis_unavailable = AsyncMock(return_value="previous insights")
    assert await service.analyze("meeting-1", "user-1") == "previous insights"
    assert transcript["text"] == "private transcript words"
    assert "private transcript words" not in caplog.text
    service.db.execute.assert_not_awaited()
