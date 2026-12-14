"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.db import session as db_session
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.identity.models import User
from backend.modules.meetings.models import (
    Meeting,
    MeetingActionProposal,
    MeetingDecision,
)
from backend.modules.meetings.repository import MeetingsRepository
from backend.modules.speech import service as speech_service
from backend.modules.speech.models import (
    SpeechJob,
)
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository
from backend.modules.speech.service import SpeechService
from backend.tests.fixtures.speech import (
    FakeDB as _FakeDB,
)
from backend.tests.fixtures.speech import (
    FakeStorage as _FakeStorage,
)
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from sqlalchemy import func, select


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
    approval_hash = "a" * 64
    approved = MeetingActionProposal(
        meeting_id=meeting.id,
        action_type="task.create",
        title="Approved",
        status="approved",
        requires_approval=True,
        idempotency_key="a",
        analysis_version=0,
        revision=1,
        parameters_hash=approval_hash,
        approved_by=user.id,
        approved_at=datetime.now(UTC),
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
            ok = await MeetingsRepository(competing).claim_action(
                meeting.id,
                approved.id,
                revision=1,
                parameters_hash=approval_hash,
                approved_by=user.id,
                approval_cutoff=datetime.now(UTC) - timedelta(hours=24),
            )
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
async def test_worker_closes_read_transaction_and_rechecks_window_access(monkeypatch):
    db = AsyncMock()
    service = SpeechService(db, storage=_FakeStorage())
    service.repo = AsyncMock()
    service.repo.list_assets.return_value = [
        SimpleNamespace(track_id="track-0", sequence=0, content_type="audio/webm", size_bytes=1)
    ]
    service._download_assets_to_file = AsyncMock()
    record = SimpleNamespace(
        id="rec",
        user_id="user",
        organization_id="org",
        mode="dictation",
        retention="standard",
        metadata_json={},
        total_audio_bytes=1,
    )
    lookup = AsyncMock(return_value=record)
    membership = AsyncMock(return_value=False)
    monkeypatch.setattr(SpeechService, "_owned", lookup)
    monkeypatch.setattr(SpeechService, "organization_membership_valid", membership)
    monkeypatch.setattr(
        speech_service,
        "resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.CLOUD_ALLOWED),
    )
    monkeypatch.setattr(speech_service, "prepare_pcm_file", AsyncMock(return_value=1))
    monkeypatch.setattr(speech_service, "iter_pcm_windows", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(speech_service.admission, "media_slot", _empty_media_slot)
    context = AsyncMock()
    context.__aenter__.return_value = AsyncMock()
    monkeypatch.setattr(db_session, "SessionLocal", lambda: context)

    async def infer(*_args, refresh_policy, **_kwargs):
        db.commit.assert_awaited_once()
        await refresh_policy()

    service.engine.transcribe_pcm_windows = infer
    with pytest.raises(SpeechError, match="Organization access denied"):
        await service._transcribe_recording(record, "user")
    lookup.assert_awaited_once_with("rec", "user", "org")
    membership.assert_awaited_once_with("org", "user")
    context.__aexit__.assert_awaited_once()


@asynccontextmanager
async def _empty_media_slot():
    yield
