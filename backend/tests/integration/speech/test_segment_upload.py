"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import asyncio

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.modules.speech.models import (
    SpeechDeletionTarget,
    SpeechRecording,
)
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository
from backend.modules.speech.service import SpeechService
from backend.tests.fixtures.speech import (
    FakeStorage as _FakeStorage,
)
from backend.tests.fixtures.speech import (
    seed_user_and_recording as _seed_user_and_recording,
)
from sqlalchemy import delete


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
