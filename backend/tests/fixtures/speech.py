"""Shared speech fakes and lazy PostgreSQL fixture."""

from __future__ import annotations

import os
import pathlib
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.config import settings
from backend.core.db import session
from backend.modules.identity.models import User
from backend.modules.speech.config import mode_limits
from backend.modules.speech.engine import EngineResult
from backend.modules.speech.media import AudioInfo
from backend.modules.speech.schemas import RecordingCreate, TranscriptionResponse
from backend.modules.speech.service import SpeechService


class FakeStorage:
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


class FakeDB:
    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def one_shot_result() -> EngineResult:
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


async def seed_user_and_recording(db, *, mode: str = "dictation"):
    user = User(
        id=uuid4().hex,
        email=f"{uuid4().hex}@example.test",
        password_hash="x",  # noqa: S106 - synthetic unusable test hash
    )
    db.add(user)
    await db.flush()
    service = SpeechService(db, storage=FakeStorage())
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
