"""Mandatory speech hardening regressions (P0/P1)."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import backend.modules.ai.models
import backend.modules.notes.models
import backend.modules.projects.models  # noqa: F401 - metadata for FK resolution
import pytest
from backend.core.config import settings
from backend.modules.speech.media import prepare_pcm_file
from backend.modules.speech.provider import SpeechError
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
            sha256=hashlib.sha256(b"abc").hexdigest(),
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
            sha256=hashlib.sha256(b"de").hexdigest(),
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


@pytest.mark.asyncio
async def test_corrupted_stored_segment_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_PUBLIC_READ", False)
    storage = _FakeStorage()
    storage.objects["part-0"] = b"tampered"
    service = SpeechService(_FakeDB(), storage=storage)
    asset = SimpleNamespace(
        track_id="track-0",
        sequence=0,
        object_key="part-0",
        size_bytes=8,
        sha256=hashlib.sha256(b"original").hexdigest(),
    )

    with pytest.raises(SpeechError) as error, tempfile.TemporaryDirectory() as directory:
        await service._download_assets_to_file([asset], f"{directory}/media.webm")

    assert error.value.status_code == 503


@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for media decoding",
)
@pytest.mark.asyncio
async def test_container_continuation_chunks_reassemble_and_decode(monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_PUBLIC_READ", False)
    result = await asyncio.to_thread(
        subprocess.run,
        [
            shutil.which("ffmpeg") or "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000",
            "-t",
            "1",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    encoded = result.stdout
    cuts = (128, len(encoded) // 2)
    chunks = (encoded[: cuts[0]], encoded[cuts[0] : cuts[1]], encoded[cuts[1] :])
    storage = _FakeStorage()
    service = SpeechService(_FakeDB(), storage=storage)
    service.repo = AsyncMock()
    service.repo.list_assets.return_value = []
    service.repo.add_asset.return_value = SimpleNamespace(object_key="final", is_original=False)
    recording = SimpleNamespace(
        id="rec-continuation", user_id="user-1", organization_id=None, duration_ms=1000
    )
    assets = []
    for sequence, chunk in enumerate(chunks):
        key = f"part-{sequence}"
        storage.objects[key] = chunk
        assets.append(
            SimpleNamespace(
                track_id="track-0",
                sequence=sequence,
                object_key=key,
                content_type="audio/webm",
                size_bytes=len(chunk),
                sha256=hashlib.sha256(chunk).hexdigest(),
                duration_ms=1000,
                codec="opus",
                channels=1,
                sample_rate=48000,
            )
        )

    with tempfile.TemporaryDirectory() as directory:
        path = f"{directory}/assembled.webm"
        await service._download_assets_to_file(assets, path)
        assert await asyncio.to_thread(Path(path).read_bytes) == encoded
        duration = await prepare_pcm_file(
            path,
            "recording.webm",
            f"{directory}/decoded.pcm",
            max_duration_seconds=2,
            max_pcm_bytes=2 * 16000 * 2,
        )
        assert 0.9 <= duration <= 1.1

    final = await service._build_final_audio(recording, assets)
    assert final is not None
    assert storage.uploaded
