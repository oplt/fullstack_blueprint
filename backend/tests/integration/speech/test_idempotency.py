"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import io
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.config import settings
from backend.modules.speech.models import (
    SpeechDeletionTarget,
    SpeechRecording,
    SpeechTranscript,
)
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository
from backend.tests.fixtures.speech import (
    one_shot_result as _one_shot_result,
)
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from fastapi import UploadFile
from sqlalchemy import func, select


@pytest.mark.asyncio
@pytest.mark.integration
async def test_one_shot_chat_transcript_survives_audio_omission_and_replay(speech_db):
    _sessions, db, user_ids = speech_db
    user, _recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    user_id = user.id
    service.engine.transcribe_upload = AsyncMock(return_value=_one_shot_result())
    upload = UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm")

    first = await service.transcribe_upload(
        upload,
        user_id=user_id,
        organization_id=None,
        mode="chat",
        persist_audio=False,
        persist_transcript=True,
        idempotency_key="stable-chat",
    )
    second = await service.transcribe_upload(
        upload,
        user_id=user_id,
        organization_id=None,
        mode="chat",
        persist_audio=False,
        persist_transcript=True,
        idempotency_key="stable-chat",
    )

    assert first.recording_id == second.recording_id
    assert first.transcript_id == second.transcript_id
    saved = await db.get(SpeechRecording, first.recording_id)
    assert saved.retention == "standard"
    assert await SpeechRepository(db).list_assets(saved.id) == []
    assert await db.get(SpeechTranscript, first.transcript_id) is not None
    service.engine.transcribe_upload.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_private_one_shot_keeps_no_recording_or_transcript(speech_db):
    _sessions, db, user_ids = speech_db
    user, _recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    service.engine.transcribe_upload = AsyncMock(return_value=_one_shot_result())
    before = await db.scalar(select(func.count()).select_from(SpeechRecording))

    response = await service.transcribe_upload(
        UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm"),
        user_id=user.id,
        organization_id=None,
        mode="dictation",
        persist_audio=False,
        persist_transcript=False,
        idempotency_key="private-key",
    )

    assert response.recording_id is None and response.transcript_id is None
    assert await db.scalar(select(func.count()).select_from(SpeechRecording)) == before


@pytest.mark.asyncio
@pytest.mark.integration
async def test_one_shot_idempotency_key_rejects_changed_retention(speech_db):
    _sessions, db, user_ids = speech_db
    user, _recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    user_id = user.id
    service.engine.transcribe_upload = AsyncMock(return_value=_one_shot_result())
    upload = UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm")
    await service.transcribe_upload(
        upload,
        user_id=user_id,
        organization_id=None,
        mode="chat",
        persist_audio=False,
        persist_transcript=True,
        idempotency_key="changed-policy",
    )

    with pytest.raises(SpeechError) as error:
        await service.transcribe_upload(
            upload,
            user_id=user_id,
            organization_id=None,
            mode="chat",
            persist_audio=True,
            persist_transcript=True,
            idempotency_key="changed-policy",
        )

    assert error.value.status_code == 409
    service.engine.transcribe_upload.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_one_shot_defaults_save_chat_text_and_note_audio(speech_db, monkeypatch):
    _sessions, db, user_ids = speech_db
    user, _recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    monkeypatch.setattr(settings, "STT_PERSIST_RECORDINGS", False)
    service.engine.transcribe_upload = AsyncMock(return_value=_one_shot_result())

    chat = await service.transcribe_upload(
        UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm"),
        user_id=user.id,
        organization_id=None,
        mode="chat",
    )
    note = await service.transcribe_upload(
        UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm"),
        user_id=user.id,
        organization_id=None,
        mode="note",
    )

    assert chat.recording_id and chat.transcript_id
    assert await SpeechRepository(db).list_assets(chat.recording_id) == []
    assert note.recording_id and note.transcript_id
    assert len(await SpeechRepository(db).list_assets(note.recording_id)) == 1
    assert not (
        await db.scalars(
            select(SpeechDeletionTarget).where(
                SpeechDeletionTarget.recording_id == note.recording_id
            )
        )
    ).all()
