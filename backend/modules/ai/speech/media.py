"""Bounded media inspection for uploaded speech recordings.

Container signatures are handled by the service as a cheap prefilter. This
module performs the authoritative validation: ffprobe inspects the container
and stream layout, then a bounded ffmpeg decode produces the normalized audio
that is measured, quota-checked and finally sent to the provider. Container
metadata is never trusted for duration enforcement.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import shutil
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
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
_DEMUXERS = {
    "m4a": "mov",
    "mp4": "mov",
    "oga": "ogg",
    "ogg": "ogg",
    "wav": "wav",
    "webm": "matroska",
}
_DURATION_TOLERANCE_SECONDS = 0.5
_DECODE_SAMPLE_RATE = 16_000
_DECODE_CHANNELS = 1
_MAX_PROBE_OUTPUT_BYTES = 1_000_000


@dataclass(frozen=True, slots=True)
class AudioInfo:
    duration_seconds: float
    codec: str
    channels: int
    sample_rate: int
    normalized_audio: bytes


def _as_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise SpeechError(503, "Audio inspection is unavailable")
    return path


def _input_format_args(filename: str) -> list[str]:
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    demuxer = _DEMUXERS.get(suffix)
    return ["-f", demuxer] if demuxer else []


async def _terminate(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    with contextlib.suppress(ProcessLookupError):
        await process.wait()


async def _run(
    command: list[str],
    *,
    timeout_seconds: float,
    stdout_limit: int = _MAX_PROBE_OUTPUT_BYTES,
) -> tuple[int, bytes]:
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(timeout_seconds):
            chunks: list[bytes] = []
            total = 0
            while process.stdout is not None:
                chunk = await process.stdout.read(65_536)
                if not chunk:
                    break
                total += len(chunk)
                if total > stdout_limit:
                    await _terminate(process)
                    raise SpeechError(415, "Unsupported audio file")
                chunks.append(chunk)
            await process.wait()
            stdout = b"".join(chunks)
    except TimeoutError:
        await _terminate(process)
        raise SpeechError(422, "Recording could not be inspected") from None
    except asyncio.CancelledError:
        await _terminate(process)
        raise
    return process.returncode or 0, stdout


async def _probe(path: str, filename: str) -> dict[str, Any]:
    ffprobe = _tool("ffprobe")
    returncode, stdout = await _run(
        [
            ffprobe,
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            *_input_format_args(filename),
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            "-i",
            path,
        ],
        timeout_seconds=settings.STT_MEDIA_INSPECTION_SECONDS,
    )
    if returncode != 0:
        raise SpeechError(415, "Unsupported audio file")
    try:
        payload = json.loads(stdout)
    except ValueError as exc:
        raise SpeechError(415, "Unsupported audio file") from exc
    if not isinstance(payload, dict):
        raise SpeechError(415, "Unsupported audio file")
    return payload


def _read_normalized(path: Path) -> tuple[int, int, bytes]:
    with wave.open(str(path), "rb") as decoded:
        return decoded.getframerate(), decoded.getnframes(), path.read_bytes()


async def _decode_normalized(path: str, filename: str) -> tuple[float, bytes]:
    """Decode a bounded, normalized PCM stream and return it with its duration."""

    ffmpeg = _tool("ffmpeg")
    cap = settings.STT_MAX_DURATION_SECONDS + 1.0
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
        output_path = Path(handle.name)
    try:
        returncode, _ = await _run(
            [
                ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file",
                *_input_format_args(filename),
                "-threads",
                "1",
                "-i",
                path,
                "-map",
                "0:a:0",
                "-vn",
                "-xerror",
                "-ac",
                str(_DECODE_CHANNELS),
                "-ar",
                str(_DECODE_SAMPLE_RATE),
                "-c:a",
                "pcm_s16le",
                "-t",
                f"{cap:.3f}",
                "-f",
                "wav",
                "-y",
                str(output_path),
            ],
            timeout_seconds=settings.STT_MEDIA_INSPECTION_SECONDS,
            stdout_limit=1024,
        )
        if returncode != 0:
            raise SpeechError(415, "Unsupported audio file")
        try:
            frame_rate, frames, normalized = await asyncio.to_thread(_read_normalized, output_path)
        except (wave.Error, EOFError) as exc:
            raise SpeechError(415, "Unsupported audio file") from exc
    finally:
        await asyncio.to_thread(output_path.unlink, missing_ok=True)

    if frame_rate <= 0:
        raise SpeechError(415, "Unsupported audio file")
    if len(normalized) > settings.STT_MAX_NORMALIZED_BYTES:
        raise SpeechError(413, "Normalized recording is too large")
    return frames / frame_rate, normalized


async def inspect_audio(audio: bytes, filename: str) -> AudioInfo:
    suffix = f".{filename.rsplit('.', 1)[-1]}" if "." in filename else ""
    with tempfile.NamedTemporaryFile(suffix=suffix) as handle:
        handle.write(audio)
        handle.flush()
        payload = await _probe(handle.name, filename)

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
        if len(audio_streams) != 1 or video_streams:
            raise SpeechError(415, "Exactly one audio stream is required")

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

        duration, normalized = await _decode_normalized(handle.name, filename)

    if not math.isfinite(duration) or duration <= 0:
        raise SpeechError(422, "Recording duration could not be determined")
    if duration > settings.STT_MAX_DURATION_SECONDS + _DURATION_TOLERANCE_SECONDS:
        raise SpeechError(422, "Recording is too long")

    return AudioInfo(
        duration_seconds=duration,
        codec=codec,
        channels=channels,
        sample_rate=sample_rate,
        normalized_audio=normalized,
    )
