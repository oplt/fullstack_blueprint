import shutil
import subprocess
import wave
from io import BytesIO

import pytest

from backend.core.config import settings
from backend.modules.ai.speech import media
from backend.modules.ai.speech.media import inspect_audio
from backend.modules.ai.speech.providers.base import SpeechError

_FFMPEG_AVAILABLE = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are required for media inspection tests",
)


def _wav_bytes(seconds: float, *, sample_rate: int = 16_000) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * int(sample_rate * seconds))
    return buffer.getvalue()


def _webm_opus_bytes(seconds: float = 1.0) -> bytes:
    result = subprocess.run(  # noqa: S603 - repo-controlled ffmpeg binary
        [
            shutil.which("ffmpeg") or "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono",
            "-t",
            f"{seconds:.3f}",
            "-c:a",
            "libopus",
            "-f",
            "webm",
            "-y",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_accepts_real_audio():
    info = await inspect_audio(_wav_bytes(0.25), "recording.wav")
    assert info.codec == "pcm_s16le"
    assert info.channels == 1
    assert info.sample_rate == 16_000
    assert 0.2 <= info.duration_seconds <= 0.4


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_measures_duration_without_container_metadata(monkeypatch):
    async def fake_probe(_path: str):
        return {
            "streams": [
                {
                    "codec_type": "audio",
                    "codec_name": "opus",
                    "channels": 1,
                    "sample_rate": "48000",
                }
            ],
            "format": {},
        }

    monkeypatch.setattr(media, "_probe", fake_probe)
    info = await inspect_audio(_webm_opus_bytes(1.0), "recording.webm")
    assert info.codec == "opus"
    assert 0.8 <= info.duration_seconds <= 1.3


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_requires_exactly_one_audio_stream(monkeypatch):
    async def fake_probe(_path: str):
        stream = {
            "codec_type": "audio",
            "codec_name": "opus",
            "channels": 1,
            "sample_rate": "48000",
        }
        return {"streams": [stream, dict(stream)], "format": {}}

    monkeypatch.setattr(media, "_probe", fake_probe)
    with pytest.raises(SpeechError) as error:
        await inspect_audio(_webm_opus_bytes(0.2), "recording.webm")
    assert error.value.status_code == 415


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_rejects_non_audio_signature_payload():
    with pytest.raises(SpeechError) as error:
        await inspect_audio(b"\x1a\x45\xdf\xa3sample", "recording.webm")
    assert error.value.status_code == 415


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_rejects_overlong_audio(monkeypatch):
    monkeypatch.setattr(settings, "STT_MAX_DURATION_SECONDS", 0.1)
    with pytest.raises(SpeechError) as error:
        await inspect_audio(_wav_bytes(1.0), "recording.wav")
    assert error.value.status_code == 422
