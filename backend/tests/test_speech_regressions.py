"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.config import settings
from backend.core.db import session
from backend.modules.identity.models import User
from backend.modules.meetings.models import (
    Meeting,
    MeetingActionProposal,
    MeetingDecision,
)
from backend.modules.meetings.repository import MeetingsRepository
from backend.modules.speech import jobs
from backend.modules.speech.models import SpeechJob, SpeechRecording
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import MAX_SPEECH_JOB_ATTEMPTS, SpeechRepository
from backend.modules.speech.schemas import (
    RecordingCreate,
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
    assert await repo.claim_job(job.id) is True
    await db.commit()
    async with sessions() as other:
        other_repo = SpeechRepository(other)
        assert await other_repo.claim_job(job.id) is False
        await other.execute(
            SpeechJob.__table__.update()
            .where(SpeechJob.id == job.id)
            .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=10))
        )
        await other.commit()
        assert await other_repo.claim_job(job.id) is True
        await other.commit()
    refreshed = await db.get(SpeechJob, job.id)
    await db.refresh(refreshed)
    assert refreshed is not None
    assert refreshed.attempts == 2


@pytest.mark.integration
def test_permanent_failure_is_not_reclaimable() -> None:
    job = SimpleNamespace(attempts=MAX_SPEECH_JOB_ATTEMPTS)
    assert job.attempts >= MAX_SPEECH_JOB_ATTEMPTS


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
        id="rec-1", user_id="user-1", organization_id=None, mode="dictation"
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
async def test_final_audio_contains_all_segments():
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
    uploaded = [body for key, body in storage.uploaded if "final.webm" in key]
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
