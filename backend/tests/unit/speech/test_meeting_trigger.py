"""Only finalized meeting transcripts enqueue meeting analysis."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.speech.service import SpeechService


@pytest.mark.asyncio
async def test_meeting_transcript_finalization_enqueues_durable_event(monkeypatch):
    service = SpeechService(AsyncMock())
    enqueue = AsyncMock()
    monkeypatch.setattr(
        "backend.modules.events.service.OutboxService",
        lambda _db: SimpleNamespace(enqueue=enqueue),
    )
    recording = SimpleNamespace(id="rec-1", mode="meeting", organization_id="org-1")
    transcript = SimpleNamespace(id="tr-1", version=2)

    await service._enqueue_transcript_finalized(recording, transcript, "user-1")

    enqueue.assert_awaited_once()
    event = enqueue.await_args.args[0]
    assert event.event_type == "speech.transcript.finalized.v1"
    assert event.aggregate_id == "rec-1"
    assert event.dedupe_key == "speech-transcript-finalized:tr-1"
    assert event.payload == {
        "recording_id": "rec-1",
        "user_id": "user-1",
        "organization_id": "org-1",
        "transcript_id": "tr-1",
        "transcript_version": 2,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dictation", "chat", "note"])
async def test_dictation_transcript_does_not_start_meeting_analysis(monkeypatch, mode):
    service = SpeechService(AsyncMock())
    enqueue = AsyncMock()
    monkeypatch.setattr(
        "backend.modules.events.service.OutboxService",
        lambda _db: SimpleNamespace(enqueue=enqueue),
    )
    recording = SimpleNamespace(id="rec-1", mode=mode, organization_id=None)
    transcript = SimpleNamespace(id="tr-1", version=1)

    await service._enqueue_transcript_finalized(recording, transcript, "user-1")

    enqueue.assert_not_awaited()
