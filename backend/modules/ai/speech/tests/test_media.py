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


def _encoded_bytes(
    *,
    container: str,
    codec: str,
    seconds: float = 1.0,
    sample_rate: int = 48_000,
    extra: tuple[str, ...] = (),
) -> bytes:
    result = subprocess.run(  # noqa: S603 - repo-controlled ffmpeg binary
        [
            shutil.which("ffmpeg") or "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={sample_rate}:cl=mono",
            "-t",
            f"{seconds:.3f}",
            "-c:a",
            codec,
            *extra,
            "-f",
            container,
            "-y",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_accepts_real_wav():
    info = await inspect_audio(_wav_bytes(0.25), "recording.wav")
    assert info.codec == "pcm_s16le"
    assert info.channels == 1
    assert info.sample_rate == 16_000
    assert 0.2 <= info.duration_seconds <= 0.4
    assert info.normalized_audio.startswith(b"RIFF")


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_accepts_mp4_aac():
    audio = _encoded_bytes(
        container="mp4",
        codec="aac",
        sample_rate=44_100,
        extra=("-movflags", "frag_keyframe+empty_moov"),
    )
    info = await inspect_audio(audio, "recording.m4a")
    assert info.codec == "aac"
    assert info.sample_rate == 44_100
    assert 0.8 <= info.duration_seconds <= 1.3
    assert info.normalized_audio.startswith(b"RIFF")


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_accepts_ogg_opus():
    audio = _encoded_bytes(container="ogg", codec="libopus")
    info = await inspect_audio(audio, "recording.ogg")
    assert info.codec == "opus"
    assert 0.8 <= info.duration_seconds <= 1.3
    assert info.normalized_audio.startswith(b"RIFF")


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_accepts_live_webm_without_duration_metadata():
    # `-live 1` omits duration metadata, matching browser MediaRecorder output.
    audio = _encoded_bytes(container="webm", codec="libopus", extra=("-live", "1"))
    info = await inspect_audio(audio, "recording.webm")
    assert info.codec == "opus"
    assert 0.8 <= info.duration_seconds <= 1.3
    assert info.normalized_audio.startswith(b"RIFF")


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_measures_duration_without_container_metadata(monkeypatch):
    async def fake_probe(_path: str, _filename: str):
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
    audio = _encoded_bytes(container="webm", codec="libopus")
    info = await inspect_audio(audio, "recording.webm")
    assert info.codec == "opus"
    assert 0.8 <= info.duration_seconds <= 1.3


@_FFMPEG_AVAILABLE
@pytest.mark.asyncio
async def test_inspect_requires_exactly_one_audio_stream(monkeypatch):
    async def fake_probe(_path: str, _filename: str):
        stream = {
            "codec_type": "audio",
            "codec_name": "opus",
            "channels": 1,
            "sample_rate": "48000",
        }
        return {"streams": [stream, dict(stream)], "format": {}}

    monkeypatch.setattr(media, "_probe", fake_probe)
    audio = _encoded_bytes(container="webm", codec="libopus", seconds=0.2)
    with pytest.raises(SpeechError) as error:
        await inspect_audio(audio, "recording.webm")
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
