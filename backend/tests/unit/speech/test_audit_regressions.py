"""Regressions for speech job scope, validation and live session results."""

import asyncio
import sys
from io import BytesIO
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.speech import diarization, media, router, streaming
from backend.modules.speech import service as service_module
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import (
    RecordingCreate,
    TranscriptionResponse,
    TranscriptionSegment,
)
from backend.modules.speech.service import SpeechService
from fastapi import HTTPException, UploadFile


@pytest.mark.asyncio
@pytest.mark.parametrize("claim_race", [False, True])
async def test_completed_organization_job_uses_persisted_scope(claim_race):
    job = SimpleNamespace(
        user_id="user",
        organization_id="org",
        recording_id="recording",
        status="pending" if claim_race else "completed",
        job_type="transcribe",
        result_json={"transcript_id": "transcript"},
    )
    db = SimpleNamespace(rollback=AsyncMock())
    service = SpeechService(db)
    service.repo = SimpleNamespace(get_job_by_id_unscoped=AsyncMock(return_value=job))
    service._owned = AsyncMock(return_value=SimpleNamespace(id="recording"))
    service._completed_job_result = AsyncMock(return_value="result")
    if claim_race:

        async def claim(_job_id):
            job.status = "completed"

        service.repo.claim_job = claim
    assert await service.execute_job("job", "user") == "result"
    service._owned.assert_awaited_once_with("recording", "user", "org")


@pytest.mark.asyncio
async def test_completed_result_keeps_organization_and_recording_scope():
    service = SpeechService(SimpleNamespace())
    service.repo = SimpleNamespace(
        get_transcript_for_user=AsyncMock(return_value=SimpleNamespace(recording_id="other"))
    )
    recording = SimpleNamespace(id="recording", organization_id="org")
    assert await service._completed_job_result({"transcript_id": "t"}, recording, "u") is None
    service.repo.get_transcript_for_user.assert_awaited_once_with("t", "u", organization_id="org")


@pytest.mark.asyncio
async def test_list_invalid_mode_returns_client_error(monkeypatch):
    service = SpeechService(SimpleNamespace())
    monkeypatch.setattr(router, "_service", lambda _db: service)
    with pytest.raises(HTTPException) as error:
        await router.list_recordings(
            db=None,
            current_user=SimpleNamespace(id="u"),
            organization_id=None,
            mode="invalid",
            conversation_id=None,
            project_id=None,
            limit=20,
            offset=0,
        )
    assert error.value.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("segmented", [False, True])
async def test_live_preserves_text_duration_and_word_offsets(monkeypatch, segmented):
    segments = (
        [
            TranscriptionSegment(
                text="hello",
                start_ms=0,
                end_ms=1000,
                words=[{"text": "hello", "start_ms": 10, "end_ms": 900}],
            )
        ]
        if segmented
        else []
    )
    transcribe = AsyncMock(
        return_value=SimpleNamespace(
            response=TranscriptionResponse(
                text="hello",
                provider="test",
                model="test",
                segments=segments,
            )
        )
    )
    monkeypatch.setattr(
        streaming, "TranscriptionEngine", lambda: SimpleNamespace(transcribe_pcm=transcribe)
    )
    monkeypatch.setattr(streaming.settings, "STT_LIVE_OVERLAP_SECONDS", 0)
    session = streaming.LiveSession(session_id="s", user_id="u")
    session.append(b"\1\0" * 16_000)
    partial = await streaming.transcribe_live(session, final=False)
    assert partial.text == "hello"
    session.append(b"\1\0" * 16_000)
    final = await streaming.transcribe_live(session, final=True)
    assert final.text == "hello hello"
    assert final.duration_ms == 2000
    if segmented:
        assert final.segments[1].words[0].start_ms == 1010
        assert final.segments[1].words[0].end_ms == 1900
    replay = await streaming.transcribe_live(session, final=True)
    assert replay == final


def test_live_state_roundtrip_preserves_zero_sequence_and_finalized():
    session = streaming.LiveSession(session_id="s", user_id="u", last_sequence=0, finalized=True)
    restored = streaming.LiveSession(session_id="s", user_id="u")
    restored.restore(session.state())
    assert restored.last_sequence == 0
    assert restored.finalized


@pytest.mark.asyncio
async def test_text_only_live_can_finalize_after_buffer_was_flushed():
    session = streaming.LiveSession(
        session_id="s", user_id="u", finalized_text="hello", offset_samples=16000
    )
    final = await streaming.transcribe_live(session, final=True)
    assert final.text == "hello"
    assert final.duration_ms == 1000


@pytest.mark.asyncio
async def test_remux_cancellation_terminates_child(monkeypatch):
    started = asyncio.Event()

    async def wait():
        started.set()
        await asyncio.Event().wait()

    process = SimpleNamespace(wait=wait)
    terminate = AsyncMock()
    monkeypatch.setattr(media, "_tool", lambda name: name)
    monkeypatch.setattr(media.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    monkeypatch.setattr(media, "_terminate", terminate)
    task = asyncio.create_task(media.remux_to_file("input.webm", "recording.webm", "output.webm"))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    terminate.assert_awaited_once_with(process)


@pytest.mark.asyncio
async def test_meeting_upload_uses_mode_specific_limit(monkeypatch):
    response = TranscriptionResponse(text="hello", provider="test", model="test")
    transcribe = AsyncMock(return_value=response)
    monkeypatch.setattr(router.settings, "STT_MAX_AUDIO_BYTES", 2)
    monkeypatch.setattr(
        router, "_service", lambda _db: SimpleNamespace(transcribe_upload=transcribe)
    )
    file = UploadFile(BytesIO(b"audio"), size=5)
    try:
        result = await router.transcribe_upload(
            file=file,
            mode="meeting",
            persist_audio=None,
            persist_transcript=None,
            processing_policy=None,
            idempotency_key=None,
            db=None,
            current_user=SimpleNamespace(id="u"),
            organization_id=None,
        )
        assert result == response
        transcribe.assert_awaited_once()
        assert file.file.closed
    finally:
        await file.close()


@pytest.mark.asyncio
async def test_local_diarization_does_not_block_event_loop(monkeypatch):
    main_thread = get_ident()

    def load(_model):
        assert get_ident() != main_thread
        return lambda _path: SimpleNamespace(
            itertracks=lambda **_kwargs: [
                (SimpleNamespace(start=0.1, end=0.9), None, "A"),
            ]
        )

    module = SimpleNamespace(Pipeline=SimpleNamespace(from_pretrained=load))
    monkeypatch.setitem(sys.modules, "pyannote.audio", module)
    turns = await diarization.PyannoteDiarizationProvider().diarize(audio_path="test.wav")
    assert turns == [diarization.SpeakerTurn("Speaker A", 100, 900)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("project_allowed", "conversation_allowed", "error"),
    [(False, True, "Project access denied"), (True, False, "Conversation access denied")],
)
async def test_create_recording_rejects_unauthorized_links(
    monkeypatch, project_allowed, conversation_allowed, error
):
    project_check = AsyncMock(return_value=project_allowed)
    conversation_check = AsyncMock(return_value=conversation_allowed)
    monkeypatch.setattr(service_module, "has_project_membership", project_check)
    monkeypatch.setattr(service_module, "owns_conversation", conversation_check)
    service = SpeechService(SimpleNamespace())
    create = AsyncMock()
    service.repo = SimpleNamespace(create_recording=create)
    with pytest.raises(SpeechError, match=error) as caught:
        await service.create_recording(
            user_id="user",
            organization_id=None,
            payload=RecordingCreate(project_id="project", conversation_id="conversation"),
        )
    assert caught.value.status_code == 403
    create.assert_not_awaited()
    project_check.assert_awaited_once_with(service.db, "project", "user")
    if project_allowed:
        conversation_check.assert_awaited_once_with(service.db, "user", "conversation")
    else:
        conversation_check.assert_not_awaited()
