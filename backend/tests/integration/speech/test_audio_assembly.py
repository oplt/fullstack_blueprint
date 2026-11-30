"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.config import settings
from backend.modules.speech.service import SpeechService
from backend.tests.fixtures.speech import (
    FakeDB as _FakeDB,
)
from backend.tests.fixtures.speech import (
    FakeStorage as _FakeStorage,
)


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
