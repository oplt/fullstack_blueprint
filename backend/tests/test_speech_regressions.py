"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import asyncio
import io
import os
import pathlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
from backend.core.config import settings
from backend.core.db import session
from backend.core.storage import ObjectStorageError
from backend.modules.ai.models import AiToolExecution, AiWorkflowCheckpoint, AiWorkflowRun
from backend.modules.events.models import OutboxEvent
from backend.modules.identity.models import User
from backend.modules.meetings.models import (
    Meeting,
    MeetingActionProposal,
    MeetingDecision,
)
from backend.modules.meetings.repository import MeetingsRepository
from backend.modules.notes.models import VoiceNote
from backend.modules.rag.ingestion import DocumentIngestionService
from backend.modules.rag.models import RagDocument
from backend.modules.rag.repository import RagRepository
from backend.modules.speech import jobs
from backend.modules.speech.config import mode_limits
from backend.modules.speech.engine import EngineResult
from backend.modules.speech.media import AudioInfo
from backend.modules.speech.models import (
    SpeechDeletionTarget,
    SpeechJob,
    SpeechRecording,
    SpeechTranscript,
)
from backend.modules.speech.provider import SpeechError, SpeechErrorKind
from backend.modules.speech.repository import MAX_SPEECH_JOB_ATTEMPTS, SpeechRepository
from backend.modules.speech.schemas import (
    RecordingCreate,
    TranscriptionResponse,
)
from backend.modules.speech.service import SpeechService


class _FakeStorage:
    is_configured = True

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.uploaded: list[tuple[str, bytes]] = []

    async def upload_bytes(self, *, object_key: str, body: bytes, **_kwargs) -> str:
        self.objects[object_key] = body
        self.uploaded.append((object_key, body))
        return object_key

    async def download_bytes(self, object_key: str) -> bytes:
        return self.objects[object_key]

    async def download_to_file(self, object_key: str, path: str) -> None:
        pathlib.Path(path).write_bytes(self.objects[object_key])  # noqa: ASYNC240

    async def upload_from_file(
        self, *, object_key: str, path: str, content_type: str, cache_control: str = ""
    ) -> str:
        del content_type, cache_control
        body = pathlib.Path(path).read_bytes()  # noqa: ASYNC240
        self.objects[object_key] = body
        self.uploaded.append((object_key, body))
        return object_key

    async def delete_object_or_raise(self, object_key: str) -> None:
        if object_key not in self.objects:
            raise RuntimeError("missing object")
        self.objects.pop(object_key, None)

    async def presigned_download_url(self, object_key: str, *, expires_in: int) -> str:
        del expires_in
        return f"https://signed.test/{object_key}"

    async def delete_object(self, object_key: str | None) -> None:
        if object_key:
            self.objects.pop(object_key, None)


class _FakeDB:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _one_shot_result() -> EngineResult:
    return EngineResult(
        response=TranscriptionResponse(
            text="saved words", provider="test", model="test", language="en"
        ),
        audio=b"\x1a\x45\xdf\xa3audio",
        filename="recording.webm",
        content_type="audio/webm",
        info=AudioInfo(
            duration_seconds=1, codec="opus", channels=1, sample_rate=16000, normalized_audio=b""
        ),
        limits=mode_limits("chat"),
    )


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
async def test_concurrent_one_shot_replay_creates_one_transcript(speech_db):
    sessions, db, user_ids = speech_db
    user, _recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    user_id = user.id
    await db.commit()
    both_started = asyncio.Event()
    calls = 0

    async def transcribe(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            both_started.set()
        await both_started.wait()
        return _one_shot_result()

    async def run():
        async with sessions() as request_db:
            service = SpeechService(request_db, storage=_FakeStorage())
            service.engine.transcribe_upload = AsyncMock(side_effect=transcribe)
            return await service.transcribe_upload(
                UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm"),
                user_id=user_id,
                organization_id=None,
                mode="chat",
                persist_audio=False,
                persist_transcript=True,
                idempotency_key="concurrent-chat",
            )

    first, second = await asyncio.gather(run(), run())
    assert first.recording_id == second.recording_id
    assert first.transcript_id == second.transcript_id
    assert calls == 2
    assert (
        await db.scalar(
            select(func.count())
            .select_from(SpeechTranscript)
            .where(SpeechTranscript.recording_id == first.recording_id)
        )
        == 1
    )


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


@pytest.mark.asyncio
@pytest.mark.integration
async def test_one_shot_storage_failure_keeps_cleanup_target(speech_db):
    _sessions, db, user_ids = speech_db
    user, _recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    service.engine.transcribe_upload = AsyncMock(return_value=_one_shot_result())
    service.storage.upload_bytes = AsyncMock(side_effect=ObjectStorageError("unavailable"))
    before = await db.scalar(select(func.count()).select_from(SpeechRecording))
    before_targets = set((await db.scalars(select(SpeechDeletionTarget.id))).all())

    with pytest.raises(SpeechError) as error:
        await service.transcribe_upload(
            UploadFile(file=io.BytesIO(b"audio"), filename="recording.webm"),
            user_id=user.id,
            organization_id=None,
            mode="note",
            persist_audio=True,
            persist_transcript=True,
            idempotency_key="storage-down",
        )

    assert error.value.status_code == 503
    assert await db.scalar(select(func.count()).select_from(SpeechRecording)) == before
    targets = list(
        (
            await db.scalars(
                select(SpeechDeletionTarget).where(SpeechDeletionTarget.id.notin_(before_targets))
            )
        ).all()
    )
    assert len(targets) == 1 and targets[0].status == "pending"
    await db.execute(delete(SpeechDeletionTarget).where(SpeechDeletionTarget.id == targets[0].id))
    await db.commit()


async def _seed_user_and_recording(db, *, mode: str = "dictation"):
    user = User(id=uuid4().hex, email=f"{uuid4().hex}@example.test", password_hash="x")
    db.add(user)
    await db.flush()
    service = SpeechService(db, storage=_FakeStorage())
    recording = await service.create_recording(
        user_id=user.id,
        organization_id=None,
        payload=RecordingCreate(mode=mode, source="upload", retention="standard"),
    )
    return user, recording, service


@pytest_asyncio.fixture
async def speech_db(monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_PUBLIC_READ", False)
    url = make_url(os.environ["DATABASE_URL"])
    if url.port == 1 and url.database == "unused":
        pytest.skip("Requires migrated disposable PostgreSQL")
    engine = create_async_engine(url, pool_size=4, max_overflow=0, pool_timeout=5)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(session, "SessionLocal", sessions)
    user_ids: list[str] = []
    try:
        async with sessions() as db:
            yield sessions, db, user_ids
    finally:
        try:
            if user_ids:
                async with sessions.begin() as cleanup:
                    await cleanup.execute(delete(User).where(User.id.in_(user_ids)))
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# P0: idempotency and authorization
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cross_user_job_idempotency_cannot_expose_transcripts(speech_db):
    _sessions, db, user_ids = speech_db
    user_a, recording_a, _service_a = await _seed_user_and_recording(db)
    user_b, recording_b, service_b = await _seed_user_and_recording(db)
    user_ids.extend([user_a.id, user_b.id])
    repo = SpeechRepository(db)
    job_a, created_a = await repo.get_or_create_job(
        await repo.get_recording(recording_a.id, user_a.id),
        idempotency_key="shared-key",
        job_type="transcribe",
    )
    job_b, created_b = await repo.get_or_create_job(
        await repo.get_recording(recording_b.id, user_b.id),
        idempotency_key="shared-key",
        job_type="transcribe",
    )
    await db.commit()
    assert created_a and created_b and job_a.id != job_b.id
    assert await repo.get_job(recording_a.id, "transcribe", "shared-key", user_id=user_b.id) is None
    assert await repo.get_job(recording_b.id, "transcribe", "shared-key", user_id=user_a.id) is None

    transcript = await repo.add_transcript(
        await repo.get_recording(recording_a.id, user_a.id),
        text="private A",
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
    leaked = await service_b._completed_job_result(
        {"transcript_id": transcript.id},
        await repo.get_recording(recording_b.id, user_b.id),
        user_b.id,
    )
    assert leaked is None


# ---------------------------------------------------------------------------
# P0: upload races and lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_capacity_reservations_never_exceed_limit(speech_db):
    sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    limit = 100

    async def reserve() -> bool:
        async with sessions() as competing:
            ok = await SpeechRepository(competing).reserve_audio_bytes(recording.id, 10, limit)
            await competing.commit()
            return ok

    outcomes = await asyncio.gather(*(reserve() for _ in range(30)))
    refreshed = await db.get(SpeechRecording, recording.id)
    assert sum(outcomes) <= limit // 10
    assert refreshed is not None
    assert refreshed.total_audio_bytes <= limit


@pytest.mark.asyncio
@pytest.mark.integration
async def test_duplicate_segment_upload_is_idempotent(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    payload = b"\x1a\x45\xdf\xa3identical"
    first = await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=payload,
        content_type="audio/webm",
        sequence=0,
    )
    second = await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=payload,
        content_type="audio/webm",
        sequence=0,
    )
    assert first.id == second.id
    assets = await SpeechRepository(db).list_assets(recording.id, original_only=True)
    assert len(assets) == 1
    refreshed = await db.get(SpeechRecording, recording.id)
    assert refreshed is not None and refreshed.total_audio_bytes == len(payload)


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("same_payload", [True, False])
async def test_concurrent_same_sequence_uploads_preserve_winner(speech_db, same_payload):
    sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)

    class BarrierStorage(_FakeStorage):
        def __init__(self):
            super().__init__()
            self.entered = 0
            self.both_entered = asyncio.Event()

        async def upload_bytes(self, *, object_key: str, body: bytes, **kwargs) -> str:
            self.entered += 1
            if self.entered == 2:
                self.both_entered.set()
            await self.both_entered.wait()
            return await super().upload_bytes(object_key=object_key, body=body, **kwargs)

    storage = BarrierStorage()
    payloads = [
        b"\x1a\x45\xdf\xa3first",
        b"\x1a\x45\xdf\xa3first" if same_payload else b"\x1a\x45\xdf\xa3other",
    ]

    async def upload(payload):
        async with sessions() as competing:
            try:
                return await SpeechService(competing, storage=storage).upload_segment(
                    recording_id=recording.id,
                    user_id=user.id,
                    data=payload,
                    content_type="audio/webm",
                    sequence=0,
                )
            except SpeechError as exc:
                return exc

    try:
        first, second = await asyncio.wait_for(
            asyncio.gather(*(upload(payload) for payload in payloads)), timeout=15
        )
        async with sessions() as verify:
            asset = await SpeechRepository(verify).get_asset(recording.id, "track-0", 0)
            current = await verify.get(SpeechRecording, recording.id)
        assert asset is not None and current is not None
        assert current.total_audio_bytes == asset.size_bytes
        assert storage.objects[asset.object_key] in payloads
        if same_payload:
            assert first.id == second.id == asset.id
        else:
            assert (
                sum(
                    isinstance(item, SpeechError) and item.status_code == 409
                    for item in (first, second)
                )
                == 1
            )
            assert len(storage.objects) == 2  # losing object is queued for cleanup
    finally:
        async with sessions.begin() as cleanup:
            await cleanup.execute(
                delete(SpeechDeletionTarget).where(
                    SpeechDeletionTarget.recording_id == recording.id
                )
            )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_finalized_recording_rejects_new_audio(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3one",
        content_type="audio/webm",
        sequence=0,
    )
    await SpeechRepository(db).set_recording_status(recording.id, "finalized")
    await db.commit()
    with pytest.raises(SpeechError) as error:
        await service.upload_segment(
            recording_id=recording.id,
            user_id=user.id,
            data=b"\x1a\x45\xdf\xa3two",
            content_type="audio/webm",
            sequence=1,
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
@pytest.mark.integration
async def test_duplicate_finalize_creates_one_job(speech_db, monkeypatch):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3one",
        content_type="audio/webm",
        sequence=0,
    )
    dispatch = AsyncMock()
    monkeypatch.setattr("backend.modules.speech.jobs.queue_recording_transcription", dispatch)
    first = await service.finalize(recording_id=recording.id, user_id=user.id)
    second = await service.finalize(recording_id=recording.id, user_id=user.id)
    assert first.job_id == second.job_id
    jobs = list(
        (await db.scalars(select(SpeechJob).where(SpeechJob.recording_id == recording.id))).all()
    )
    assert len(jobs) == 1


# ---------------------------------------------------------------------------
# P0: jobs, recovery, retries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_abandoned_job_lease_is_reclaimable(speech_db):
    sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="abandoned",
        job_type="transcribe",
    )
    await db.commit()
    token = await repo.claim_job(job.id)
    assert token is not None
    await db.commit()
    async with sessions() as other:
        other_repo = SpeechRepository(other)
        assert await other_repo.claim_job(job.id) is None
        await other.execute(
            SpeechJob.__table__.update()
            .where(SpeechJob.id == job.id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=10))
        )
        await other.commit()
        assert await other_repo.claim_job(job.id) is not None
        await other.commit()
    refreshed = await db.get(SpeechJob, job.id)
    await db.refresh(refreshed)
    assert refreshed is not None
    assert refreshed.attempts == 2


@pytest.mark.asyncio
@pytest.mark.integration
async def test_permanent_failure_is_not_reclaimable(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="invalid-audio",
        job_type="transcribe",
    )
    await db.commit()
    token = await repo.claim_job(job.id)
    assert token is not None
    assert await repo.finish_job(
        job.id, claim_token=token, status="failed", error_code="invalid_request"
    )
    await db.commit()

    assert await repo.claim_job(job.id) is None
    assert job.id not in {item.id for item in await repo.list_recoverable_jobs()}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_exhausted_running_job_is_failed_by_recovery(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="exhausted",
        job_type="transcribe",
    )
    await db.execute(
        SpeechJob.__table__.update()
        .where(SpeechJob.id == job.id)
        .values(
            status="running",
            attempts=MAX_SPEECH_JOB_ATTEMPTS,
            lease_expires_at=datetime.now(UTC) + timedelta(minutes=1),
        )
    )
    await db.commit()

    assert await repo.fail_exhausted_jobs() == 0
    await db.execute(
        SpeechJob.__table__.update()
        .where(SpeechJob.id == job.id)
        .values(
            lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
    )
    await db.commit()
    assert await repo.fail_exhausted_jobs() == 1
    await db.commit()
    await db.refresh(job)
    assert job.status == "failed" and job.error_code == "attempts_exhausted"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_lost_claim_cannot_resurrect_deleted_recording(speech_db):
    sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="stale-failure",
        job_type="transcribe",
    )
    await db.commit()
    job_id, recording_id = job.id, recording.id

    async def lose_claim(*_args):
        async with sessions.begin() as other:
            await other.execute(
                SpeechJob.__table__.update()
                .where(SpeechJob.id == job_id)
                .values(attempts=SpeechJob.attempts + 1, status="running")
            )
            await other.execute(
                SpeechRecording.__table__.update()
                .where(SpeechRecording.id == recording_id)
                .values(status="deleted", deleted_at=datetime.now(UTC))
            )
        raise SpeechError(503, "Provider unavailable", kind=SpeechErrorKind.UNAVAILABLE)

    service._transcribe_recording = lose_claim
    with pytest.raises(SpeechError):
        await service.execute_job(job_id, user.id)

    async with sessions() as other:
        current_recording = await other.get(SpeechRecording, recording_id)
        current_job = await other.get(SpeechJob, job_id)
        assert current_recording.status == "deleted"
        assert current_job.status == "running"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_recovered_reprocess_job_persists_one_revised_transcript(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    original = await repo.add_transcript(
        await repo.get_recording(recording.id, user.id),
        text="original",
        kind="original",
        status="final",
        language="en",
        provider="test",
        model="test",
        revision=1,
        processing_ms=1,
        created_by_user_id=None,
    )
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="recovered-reprocess",
        job_type="reprocess",
        parent_transcript_id=original.id,
    )
    await db.commit()
    service._transcribe_recording = AsyncMock(
        return_value=(
            SimpleNamespace(
                text="revised",
                status="final",
                language="en",
                provider="test",
                model="test",
                revision=2,
                processing_ms=1,
                segments=[],
            ),
            1000,
        )
    )

    first = await service.execute_job(job.id, user.id)
    second = await service.execute_job(job.id, user.id)

    assert first.id == second.id
    assert first.kind == "revised" and first.parent_transcript_id == original.id
    assert (
        await db.scalar(
            select(func.count())
            .select_from(SpeechTranscript)
            .where(SpeechTranscript.recording_id == recording.id)
        )
        == 2
    )
    service._transcribe_recording.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_transient_failure_retries_with_backoff_then_stops(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="transient-failure",
        job_type="transcribe",
    )
    await db.commit()
    job_id = job.id
    user_id = user.id
    service._transcribe_recording = AsyncMock(
        side_effect=SpeechError(503, "Unavailable", kind=SpeechErrorKind.UNAVAILABLE)
    )

    for attempt in range(1, MAX_SPEECH_JOB_ATTEMPTS + 1):
        with pytest.raises(SpeechError):
            await service.execute_job(job_id, user_id)
        await db.refresh(job)
        assert job.attempts == attempt
        if attempt < MAX_SPEECH_JOB_ATTEMPTS:
            assert job.status == "pending"
            assert job.next_attempt_at > datetime.now(UTC)
            assert await repo.claim_job(job_id) is None
            await db.execute(
                SpeechJob.__table__.update()
                .where(SpeechJob.id == job_id)
                .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            await db.commit()
        else:
            assert job.status == "failed"
            assert await repo.claim_job(job_id) is None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_lost_assembly_claim_rolls_back_final_asset(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3audio",
        content_type="audio/webm",
        sequence=0,
    )
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="assemble-lost",
        job_type="assemble",
    )
    await db.commit()
    job_id, recording_id, user_id = job.id, recording.id, user.id
    service.repo.finish_job = AsyncMock(return_value=False)

    with pytest.raises(SpeechError, match="lease was lost"):
        await service.execute_job(job_id, user_id)

    assets = await repo.list_assets(recording_id)
    assert all(asset.is_original for asset in assets)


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


# ---------------------------------------------------------------------------
# P1: transcript versions and audio playback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_transcript_versions_are_atomic(speech_db):
    sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await db.commit()

    async def add_version() -> int:
        async with sessions() as competing:
            repo = SpeechRepository(competing)
            record = await repo.get_recording(recording.id, user.id)
            transcript = await repo.add_transcript(
                record,
                text="version",
                kind="original",
                status="final",
                language="en",
                provider="test",
                model="test",
                revision=1,
                processing_ms=1,
                created_by_user_id=None,
            )
            await competing.commit()
            return transcript.version

    versions = await asyncio.gather(add_version(), add_version())
    assert sorted(versions) == [1, 2]


@pytest.mark.asyncio
async def test_reprocess_uses_fresh_idempotency_keys():
    service = SpeechService(_FakeDB(), storage=_FakeStorage())
    service.repo = AsyncMock()
    service.repo.get_transcript_for_user.return_value = SimpleNamespace(
        id="tr-1", recording_id="rec-1", language="en", provider="p", model="m", revision=1
    )
    service.repo.get_recording.return_value = SimpleNamespace(
        id="rec-1",
        user_id="user-1",
        organization_id=None,
        mode="dictation",
        status="completed",
    )
    keys: list[str] = []

    async def get_or_create(_recording, *, idempotency_key, **_kwargs):
        keys.append(idempotency_key)
        return SimpleNamespace(id=f"job-{len(keys)}"), True

    service.repo.get_or_create_job.side_effect = get_or_create
    service.execute_job = AsyncMock(return_value=SimpleNamespace(id="tr-2", segments=[]))
    await service.reprocess("tr-1", "user-1")
    await service.reprocess("tr-1", "user-1")
    assert keys[0] != keys[1]
    assert all(key.startswith("reprocess:rec-1:") for key in keys)


@pytest.mark.asyncio
async def test_final_audio_contains_all_segments(monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_PUBLIC_READ", False)
    storage = _FakeStorage()
    service = SpeechService(_FakeDB(), storage=storage)
    service.repo = AsyncMock()
    recording = SimpleNamespace(
        id="rec-1",
        user_id="user-1",
        organization_id=None,
        status="recording",
        duration_ms=2000,
        language=None,
        error_code=None,
    )
    assets = [
        SimpleNamespace(
            track_id="track-0",
            sequence=0,
            object_key="part-0",
            content_type="audio/webm",
            size_bytes=3,
            sha256="a",
            duration_ms=1000,
            codec="opus",
            channels=1,
            sample_rate=48000,
        ),
        SimpleNamespace(
            track_id="track-0",
            sequence=1,
            object_key="part-1",
            content_type="audio/webm",
            size_bytes=2,
            sha256="b",
            duration_ms=1000,
            codec="opus",
            channels=1,
            sample_rate=48000,
        ),
    ]
    storage.objects["part-0"] = b"abc"
    storage.objects["part-1"] = b"de"
    service.repo.list_assets.return_value = []
    service.repo.add_asset.return_value = SimpleNamespace(object_key="final", is_original=False)

    final = await service._build_final_audio(recording, assets)

    assert final is not None
    uploaded = [body for key, body in storage.uploaded if key.endswith(".webm")]
    assert uploaded == [b"abcde"]


# ---------------------------------------------------------------------------
# P0: meeting action atomicity / reanalysis preservation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_meeting_action_claim_is_atomic_and_reanalysis_preserves_history(speech_db):
    sessions, db, user_ids = speech_db
    user = User(id=uuid4().hex, email=f"{uuid4().hex}@example.test", password_hash="x")
    db.add(user)
    await db.flush()
    user_ids.append(user.id)
    meeting = Meeting(user_id=user.id, title="Test", status="completed")
    db.add(meeting)
    await db.flush()
    approved = MeetingActionProposal(
        meeting_id=meeting.id,
        action_type="task.create",
        title="Approved",
        status="approved",
        requires_approval=True,
        idempotency_key="a",
        analysis_version=0,
    )
    executed = MeetingActionProposal(
        meeting_id=meeting.id,
        action_type="task.create",
        title="Executed",
        status="executed",
        requires_approval=True,
        idempotency_key="b",
        analysis_version=0,
    )
    proposed = MeetingActionProposal(
        meeting_id=meeting.id,
        action_type="task.create",
        title="Old proposal",
        status="proposed",
        requires_approval=True,
        idempotency_key="c",
        analysis_version=0,
    )
    decision = MeetingDecision(
        meeting_id=meeting.id,
        title="Old decision",
        status="proposed",
        analysis_version=0,
    )
    db.add_all([approved, executed, proposed, decision])
    await db.commit()

    async def claim() -> bool:
        async with sessions() as competing:
            ok = await MeetingsRepository(competing).claim_action(meeting.id, approved.id)
            await competing.commit()
            return ok

    outcomes = await asyncio.gather(claim(), claim())
    assert sorted(outcomes) == [False, True]

    repo = MeetingsRepository(db)
    version = await repo.next_analysis_version(meeting.id)
    await repo.supersede_unapproved(meeting.id, version)
    await db.commit()
    await db.refresh(approved)
    await db.refresh(executed)
    await db.refresh(proposed)
    await db.refresh(decision)
    assert approved.status == "executing"
    assert executed.status == "executed"
    assert proposed.status == "superseded"
    assert decision.status == "superseded"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_personal_and_organization_scope_are_disjoint(speech_db):
    _sessions, db, user_ids = speech_db
    user, personal, _service = await _seed_user_and_recording(db)
    _user2, organizational_response, _service2 = await _seed_user_and_recording(db)
    user_ids.extend([user.id, _user2.id])
    repo = SpeechRepository(db)
    organizational = await repo.get_recording(organizational_response.id, _user2.id)
    assert organizational is not None
    organizational.user_id = user.id
    organizational.organization_id = "org-1"
    await db.commit()
    assert await repo.get_recording(personal.id, user.id, organization_id=None) is not None
    assert await repo.get_recording(organizational.id, user.id, organization_id=None) is None
    assert await repo.get_recording(organizational.id, user.id, organization_id="org-1") is not None
    personal_rows, _ = await repo.list_recordings(user.id, limit=20, offset=0, organization_id=None)
    assert {row.id for row in personal_rows} == {personal.id}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_finalize_without_transcription_creates_no_job(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3one",
        content_type="audio/webm",
        sequence=0,
    )
    result = await service.finalize(recording_id=recording.id, user_id=user.id, transcribe=False)
    assert result.job_id is None
    assert result.recording.status == "finalized"
    count = await db.scalar(
        select(func.count()).select_from(SpeechJob).where(SpeechJob.recording_id == recording.id)
    )
    assert count == 0


@pytest.mark.asyncio
@pytest.mark.integration
async def test_stale_worker_cannot_finish_or_renew_after_reclaim(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    job, _ = await repo.get_or_create_job(
        await repo.get_recording(recording.id, user.id),
        idempotency_key="fenced",
        job_type="transcribe",
    )
    await db.commit()
    first = await repo.claim_job(job.id)
    assert first is not None
    await db.commit()
    await db.execute(
        SpeechJob.__table__.update()
        .where(SpeechJob.id == job.id)
        .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=5))
    )
    await db.commit()
    second = await repo.claim_job(job.id)
    assert second is not None and second != first
    await db.commit()
    assert await repo.renew_job_lease(job.id, first) is False
    assert await repo.finish_job(job.id, claim_token=first, status="completed", result={}) is False
    assert await repo.owns_claim(job.id, second) is True


@pytest.mark.asyncio
@pytest.mark.integration
async def test_deletion_is_idempotent_and_uses_durable_targets(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    storage = service.storage
    await service.upload_segment(
        recording_id=recording.id,
        user_id=user.id,
        data=b"\x1a\x45\xdf\xa3delete-me",
        content_type="audio/webm",
        sequence=0,
    )
    key = next(iter(storage.objects))
    await service.delete_recording(recording.id, user.id)
    await service.delete_recording(recording.id, user.id)
    targets = list(
        (
            await db.scalars(
                select(SpeechDeletionTarget).where(
                    SpeechDeletionTarget.recording_id == recording.id
                )
            )
        ).all()
    )
    assert targets and all(target.status == "completed" for target in targets)
    assert key not in storage.objects


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_deletion_workers_do_not_delete_twice(speech_db, monkeypatch):
    sessions, db, user_ids = speech_db
    user, recording, _service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    storage = _FakeStorage()
    storage.objects["orphan"] = b"unreferenced"
    repo = SpeechRepository(db)
    await repo.add_deletion_targets(recording_id=recording.id, object_keys=["orphan"])
    await db.commit()
    original_list = SpeechRepository.list_due_deletion_targets
    selected = 0
    both_selected = asyncio.Event()

    async def synchronized_list(self, *, limit=100):
        nonlocal selected
        result = await original_list(self, limit=limit)
        selected += 1
        if selected == 2:
            both_selected.set()
        await both_selected.wait()
        return result

    monkeypatch.setattr(SpeechRepository, "list_due_deletion_targets", synchronized_list)
    try:

        async def run_worker():
            async with sessions() as worker_db:
                return await SpeechService(worker_db, storage=storage).process_deletion_targets()

        outcomes = await asyncio.wait_for(asyncio.gather(run_worker(), run_worker()), timeout=10)
        assert sum(outcomes) == 1
        assert "orphan" not in storage.objects
    finally:
        async with sessions.begin() as cleanup:
            await cleanup.execute(
                delete(SpeechDeletionTarget).where(
                    SpeechDeletionTarget.recording_id == recording.id
                )
            )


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
async def test_explicit_source_delete_removes_derived_notes_and_meetings(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    note = VoiceNote(user_id=user.id, recording_id=recording.id, title="Derived", body="secret")
    meeting = Meeting(user_id=user.id, recording_id=recording.id, title="Derived", summary="secret")
    db.add_all([note, meeting])
    await db.flush()
    action = MeetingActionProposal(
        meeting_id=meeting.id,
        title="Private follow-up",
        idempotency_key="private-action",
        evidence_json=[{"quote": "secret"}],
    )
    db.add(action)
    await db.flush()
    workflow = AiWorkflowRun(
        user_id=user.id,
        tenant_id=user.id,
        idempotency_key=f"meeting-action:{action.id}",
        state_json={"evidence": "secret"},
    )
    db.add(workflow)
    await db.flush()
    checkpoint = AiWorkflowCheckpoint(
        workflow_run_id=workflow.id,
        sequence=1,
        status="completed",
        state_json={"evidence": "secret"},
    )
    execution = AiToolExecution(
        workflow_run_id=workflow.id,
        tool_identifier="meeting.task.create",
        tool_version=1,
        input_hash="hash",
        idempotency_key=f"meeting-action:{action.id}",
        side_effect="write",
        input_json={"evidence": "secret"},
    )
    db.add_all([checkpoint, execution])
    await db.commit()
    note_id, meeting_id, workflow_id = note.id, meeting.id, workflow.id
    checkpoint_id, execution_id = checkpoint.id, execution.id

    await service.delete_recording(recording.id, user.id)

    db.expire_all()
    assert await db.get(VoiceNote, note_id) is None
    assert await db.get(Meeting, meeting_id) is None
    assert await db.get(AiWorkflowRun, workflow_id) is None
    assert await db.get(AiWorkflowCheckpoint, checkpoint_id) is None
    assert await db.get(AiToolExecution, execution_id) is None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_deleted_recording_rejects_stale_job_completion(speech_db):
    _sessions, db, user_ids = speech_db
    user, recording, service = await _seed_user_and_recording(db)
    user_ids.append(user.id)
    repo = SpeechRepository(db)
    owned = await repo.get_recording(recording.id, user.id)
    job, _ = await repo.get_or_create_job(
        owned, idempotency_key="delete-race", job_type="transcribe"
    )
    await db.commit()
    token = await repo.claim_job(job.id)
    assert token is not None
    await db.commit()

    await service.delete_recording(recording.id, user.id)

    assert not await repo.finish_job(
        job.id, claim_token=token, status="completed", result={"transcript_id": "stale"}
    )
    assert (await repo.get_job_by_id_unscoped(job.id)).status == "cancelled"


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
    await db.flush()
    meeting.metadata_json = {"rag_document_id": document.id}
    await db.commit()
    transcript_id, document_id, meeting_id = transcript.id, document.id, meeting.id

    await service.expire_transcripts(recording.id, user.id)

    assert await repo.get_transcript_for_user(transcript_id, user.id) is None
    saved = await db.get(Meeting, meeting_id)
    assert saved is not None and "rag_document_id" not in saved.metadata_json
    indexed = await db.get(RagDocument, document_id)
    assert indexed is not None and indexed.deleted_at is not None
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
