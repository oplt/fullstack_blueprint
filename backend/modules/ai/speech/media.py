"""Bounded media inspection for uploaded speech recordings.

Container signatures are handled by the service as a cheap prefilter. This
module performs the authoritative decode-level inspection with ffprobe so that
duration, stream layout, codec and rate limits cannot be bypassed by a client.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from dataclasses import dataclass
from typing import Any

from backend.core.config import settings
from backend.modules.ai.speech.providers.base import SpeechError

_ALLOWED_CODECS = frozenset(
    {
        "aac",
        "flac",
        "mp3",
        "opus",
        "pcm_f32le",
        "pcm_s16le",
        "pcm_s24le",
        "pcm_s32le",
        "pcm_u8",
        "vorbis",
    }
)
_DURATION_TOLERANCE_SECONDS = 0.5


@dataclass(frozen=True, slots=True)
class AudioInfo:
    duration_seconds: float
    codec: str
    channels: int
    sample_rate: int


def _as_float(value: object) -> float | None:
    try:
        parsed = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _as_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


async def _probe(path: str) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise SpeechError(503, "Audio inspection is unavailable")

    process = await asyncio.create_subprocess_exec(
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-i",
        path,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(
            process.communicate(),
            timeout=settings.STT_MEDIA_INSPECTION_SECONDS,
        )
    except TimeoutError:
        process.kill()
        await process.wait()
        raise SpeechError(422, "Recording could not be inspected") from None

    if process.returncode != 0:
        raise SpeechError(415, "Unsupported audio file")
    try:
        payload = json.loads(stdout)
    except ValueError as exc:
        raise SpeechError(415, "Unsupported audio file") from exc
    if not isinstance(payload, dict):
        raise SpeechError(415, "Unsupported audio file")
    return payload


async def inspect_audio(audio: bytes, filename: str) -> AudioInfo:
    suffix = f".{filename.rsplit('.', 1)[-1]}" if "." in filename else ""
    with tempfile.NamedTemporaryFile(suffix=suffix) as handle:
        handle.write(audio)
        handle.flush()
        payload = await _probe(handle.name)

    streams = payload.get("streams")
    if not isinstance(streams, list):
        raise SpeechError(415, "Unsupported audio file")

    audio_streams = [
        stream
        for stream in streams
        if isinstance(stream, dict) and stream.get("codec_type") == "audio"
    ]
    video_streams = [
        stream
        for stream in streams
        if isinstance(stream, dict)
        and stream.get("codec_type") == "video"
        and not (stream.get("disposition") or {}).get("attached_pic")
    ]
    if video_streams or not audio_streams:
        raise SpeechError(415, "Unsupported audio file")

    stream = audio_streams[0]
    codec = str(stream.get("codec_name") or "").lower()
    if codec not in _ALLOWED_CODECS:
        raise SpeechError(415, "Unsupported audio codec")

    channels = _as_int(stream.get("channels"))
    if channels <= 0 or channels > settings.STT_MAX_CHANNELS:
        raise SpeechError(415, "Unsupported audio channel layout")

    sample_rate = _as_int(stream.get("sample_rate"))
    if not settings.STT_MIN_SAMPLE_RATE <= sample_rate <= settings.STT_MAX_SAMPLE_RATE:
        raise SpeechError(415, "Unsupported audio sample rate")

    duration = _as_float(stream.get("duration"))
    if duration is None:
        duration = _as_float((payload.get("format") or {}).get("duration"))
    if duration is None:
        raise SpeechError(422, "Recording duration could not be determined")
    if duration > settings.STT_MAX_DURATION_SECONDS + _DURATION_TOLERANCE_SECONDS:
        raise SpeechError(422, "Recording is too long")

    return AudioInfo(
        duration_seconds=duration,
        codec=codec,
        channels=channels,
        sample_rate=sample_rate,
    )
