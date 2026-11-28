import shutil
import wave
from io import BytesIO

import pytest

from backend.core.config import settings
from backend.modules.ai.speech.media import inspect_audio
from backend.modules.ai.speech.providers.base import SpeechError

_FFPROBE_AVAILABLE = pytest.mark.skipif(
    shutil.which("ffprobe") is None, reason="ffprobe is required for media inspection tests"
)


def _wav_bytes(seconds: float, *, sample_rate: int = 16_000) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(b"\x00\x00" * int(sample_rate * seconds))
    return buffer.getvalue()


@_FFPROBE_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_accepts_real_audio():
    info = await inspect_audio(_wav_bytes(0.25), "recording.wav")
    assert info.codec == "pcm_s16le"
    assert info.channels == 1
    assert info.sample_rate == 16_000
    assert 0.2 <= info.duration_seconds <= 0.4


@_FFPROBE_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_rejects_non_audio_signature_payload():
    with pytest.raises(SpeechError) as error:
        await inspect_audio(b"\x1a\x45\xdf\xa3sample", "recording.webm")
    assert error.value.status_code == 415


@_FFPROBE_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_rejects_overlong_audio(monkeypatch):
    monkeypatch.setattr(settings, "STT_MAX_DURATION_SECONDS", 0.1)
    with pytest.raises(SpeechError) as error:
        await inspect_audio(_wav_bytes(1.0), "recording.wav")
    assert error.value.status_code == 422
