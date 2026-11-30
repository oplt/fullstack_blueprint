"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import asyncio
import io
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.modules.speech.models import (
    SpeechDeletionTarget,
    SpeechTranscript,
)
from backend.modules.speech.repository import SpeechRepository
from backend.modules.speech.service import SpeechService
from backend.tests.fixtures.speech import (
    FakeStorage as _FakeStorage,
)
from backend.tests.fixtures.speech import (
    one_shot_result as _one_shot_result,
)
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from fastapi import UploadFile
from sqlalchemy import delete, func, select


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
