"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.config import settings
from backend.modules.events.models import OutboxEvent
from backend.modules.meetings.models import (
    Meeting,
)
from backend.modules.notes.models import VoiceNote
from backend.modules.rag.ingestion import DocumentIngestionService
from backend.modules.rag.models import RagDocument
from backend.modules.rag.repository import RagRepository
from backend.modules.speech import deletion
from backend.modules.speech.repository import SpeechRepository
from backend.modules.speech.schemas import (
    RecordingCreate,
)
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from sqlalchemy import select


@pytest.mark.asyncio
@pytest.mark.integration
async def test_standard_audio_expiry_keeps_saved_content(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3old",
        content_type="audio/webm",
        sequence=0,
    )
    repo = SpeechRepository(db)
    owned = await repo.get_recording(recording.id, user.id)
    owned.status = "completed"
    transcript = await repo.add_transcript(
        owned,
        text="saved words",
        kind="original",
        status="final",
        language="en",
        provider="test",
        model="test",
        revision=1,
        processing_ms=1,
        created_by_user_id=None,
    )
    note = VoiceNote(
        user_id=user.id,
        recording_id=recording.id,
        transcript_id=transcript.id,
        title="Saved note",
        body="saved words",
    )
    db.add(note)
    await db.commit()

    await service.expire_audio(recording.id, user.id)

    assert await repo.list_assets(recording.id) == []
    assert await repo.get_transcript_for_user(transcript.id, user.id) is not None
    assert await db.get(VoiceNote, note.id) is not None
    assert await repo.get_recording(recording.id, user.id) is not None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_retention_scans_audio_and_transcripts_independently(speech_db, monkeypatch):
    monkeypatch.setattr(settings, "STT_STANDARD_RETENTION_DAYS", 90)
    monkeypatch.setattr(settings, "STT_TRANSCRIPT_RETENTION_DAYS", 90)
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3old",
        content_type="audio/webm",
        sequence=0,
    )
    repo = SpeechRepository(db)
    owned = await repo.get_recording(recording.id, user.id)
    owned.status = "completed"
    owned.created_at = datetime.now(UTC) - timedelta(days=91)
    await repo.add_transcript(
        owned,
        text="old transcript",
        kind="original",
        status="final",
        language="en",
        provider="test",
        model="test",
        revision=1,
        processing_ms=1,
        created_by_user_id=None,
    )
    await db.commit()

    assert recording.id in {item.id for item in await repo.list_expired_recordings()}
    assert recording.id in {item.id for item in await repo.list_expired_transcript_recordings()}
    await service.expire_audio(recording.id, user.id)
    assert recording.id not in {item.id for item in await repo.list_expired_recordings()}
    assert recording.id in {item.id for item in await repo.list_expired_transcript_recordings()}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_transcript_expiry_keeps_saved_meeting_and_queues_index_cleanup(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    owned = await repo.get_recording(recording.id, user.id)
    transcript = await repo.add_transcript(
        owned,
        text="confidential words",
        kind="original",
        status="final",
        language="en",
        provider="test",
        model="test",
        revision=1,
        processing_ms=1,
        created_by_user_id=None,
    )
    meeting = Meeting(user_id=user.id, recording_id=recording.id, title="Saved meeting")
    db.add(meeting)
    await db.flush()
    document = RagDocument(
        user_id=user.id,
        filename="meeting.txt",
        original_filename="meeting.txt",
        content_type="text/plain",
        storage_path="meeting-object",
        status="indexed",
        metadata_json=f'{{"meeting_id": "{meeting.id}"}}',
    )
    db.add(document)
    minutes = RagDocument(
        user_id=user.id,
        filename="minutes.txt",
        original_filename="minutes.txt",
        content_type="text/plain",
        storage_path="minutes-object",
        status="indexed",
        metadata_json=f'{{"meeting_id": "{meeting.id}"}}',
    )
    db.add(minutes)
    await db.flush()
    meeting.metadata_json = {
        "rag_document_id": document.id,
        "rag_minutes_document_id": minutes.id,
    }
    await db.commit()
    transcript_id, document_id, meeting_id = transcript.id, document.id, meeting.id

    await service.expire_transcripts(recording.id, user.id)

    assert await repo.get_transcript_for_user(transcript_id, user.id) is None
    saved = await db.get(Meeting, meeting_id)
    assert saved is not None and "rag_document_id" not in saved.metadata_json
    assert "rag_minutes_document_id" not in saved.metadata_json
    indexed = await db.get(RagDocument, document_id)
    assert indexed is not None and indexed.deleted_at is not None
    minutes_index = await db.get(RagDocument, minutes.id)
    assert minutes_index is not None and minutes_index.deleted_at is not None
    event = await db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.aggregate_id == document_id,
            OutboxEvent.event_type == "rag.cleanup.queued.v1",
        )
    )
    assert event is not None

    cleanup = object.__new__(DocumentIngestionService)
    cleanup.db = db
    cleanup.repo = RagRepository(db)
    cleanup.vector_store = SimpleNamespace(delete_document=AsyncMock())
    cleanup.storage = SimpleNamespace(delete_document=AsyncMock())
    await cleanup.cleanup_deleted_document(
        document_id=document_id, user_id=user.id, storage_path="meeting-object"
    )
    await db.refresh(indexed)
    assert indexed.cleanup_completed_at is not None
    assert indexed.storage_path is None
    assert document_id not in {
        item.id for item in await cleanup.repo.list_deleted_documents_pending_cleanup()
    }


@pytest.mark.asyncio
@pytest.mark.integration
async def test_shared_legacy_meeting_index_survives_one_source_deletion(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    second_recording = await service.create_recording(
        user_id=user.id,
        organization_id=None,
        payload=RecordingCreate(mode="meeting", source="upload", retention="standard"),
    )
    first = Meeting(user_id=user.id, recording_id=recording.id, title="First")
    second = Meeting(user_id=user.id, recording_id=second_recording.id, title="Independent")
    db.add_all([first, second])
    await db.flush()
    document = RagDocument(
        user_id=user.id,
        filename="shared.txt",
        original_filename="shared.txt",
        content_type="text/plain",
        storage_path="shared-object",
        status="indexed",
        metadata_json=f'{{"meeting_id": "{first.id}"}}',
    )
    db.add(document)
    await db.flush()
    first.metadata_json = {"rag_document_id": document.id}
    second.metadata_json = {"rag_document_id": document.id}
    await db.commit()

    await service.delete_recording(recording.id, user.id)

    await db.refresh(document)
    assert document.deleted_at is None
    assert await db.get(Meeting, second.id) is not None

    await service.delete_recording(second_recording.id, user.id)
    await db.refresh(document)
    assert document.deleted_at is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("shared", [False, True])
async def test_expiry_cleans_both_indexes_and_preserves_shared_documents(monkeypatch, shared):

    meeting = SimpleNamespace(
        id="meeting",
        metadata_json={
            "rag_document_id": "transcript-index",
            "rag_minutes_document_id": "minutes-index",
            "other": True,
        },
    )
    documents = [
        SimpleNamespace(
            id=key,
            user_id="user",
            project_id="project",
            storage_path=key,
            metadata_json='{"meeting_id": "meeting"}',
        )
        for key in ("transcript-index", "minutes-index")
    ]
    db = AsyncMock()
    db.scalars.return_value = SimpleNamespace(all=lambda: [meeting])
    db.get.return_value = meeting
    db.scalar.return_value = "another-meeting" if shared else None
    rag = AsyncMock()
    rag.get_document.side_effect = documents
    enqueue = AsyncMock()
    monkeypatch.setattr(deletion, "RagRepository", lambda _db: rag)
    monkeypatch.setattr(deletion, "enqueue_rag_event", enqueue)
    scopes = await deletion.purge_derived_content(
        db, SimpleNamespace(id="recording", user_id="user"), retain_saved=True
    )
    assert meeting.metadata_json == {"other": True}
    assert rag.soft_delete_document.await_count == (0 if shared else 2)
    assert enqueue.await_count == (0 if shared else 2)
    assert scopes == (set() if shared else {("user", "project")})
