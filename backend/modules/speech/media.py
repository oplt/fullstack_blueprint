"""Validate uploaded speech audio and produce bounded, normalized PCM WAV.

The container is inspected before decoding. Duration and size are enforced
against actual decoded samples, never against untrusted container metadata.
Only the input is written to disk; FFmpeg streams raw PCM through a bounded
pipe and Python adds the WAV header required by the existing speech providers.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import math
import shutil
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.config import settings
from backend.modules.speech.provider import SpeechError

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
    "aac": "aac",
    "flac": "flac",
    "m4a": "mov",
    "mp3": "mp3",
    "mp4": "mov",
    "oga": "ogg",
    "ogg": "ogg",
    "wav": "wav",
    "webm": "matroska",
}
_DURATION_TOLERANCE_SECONDS = 0.5
_DECODE_SAMPLE_RATE = 16_000
_DECODE_CHANNELS = 1
_SAMPLE_WIDTH = 2
_FRAME_BYTES = _DECODE_CHANNELS * _SAMPLE_WIDTH
_WAV_HEADER_BYTES = 44  # Standard PCM WAV written by wave.
_MAX_PROBE_OUTPUT_BYTES = 1_000_000
_READ_CHUNK_BYTES = 65_536


@dataclass(frozen=True, slots=True)
class AudioInfo:
    duration_seconds: float
    codec: str
    channels: int
    sample_rate: int
    normalized_audio: bytes
    # Raw little-endian signed 16-bit mono PCM at 16 kHz. Passing this directly
    # to faster-whisper avoids decoding the WAV a second time.
    normalized_pcm: bytes = b""


def _as_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return 0


def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise SpeechError(503, "Audio inspection is unavailable")
    return path


def _suffix(filename: str) -> str:
    suffix = Path(filename).suffix.lower().removeprefix(".")
    if suffix not in _DEMUXERS:
        raise SpeechError(415, "Unsupported audio container")
    return suffix


def _input_format_args(filename: str) -> list[str]:
    return ["-f", _DEMUXERS[_suffix(filename)]]


async def _terminate(process: asyncio.subprocess.Process) -> None:
    """Kill the child and drain its pipe so a full pipe cannot block wait()."""
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
    # A subprocess transport can remain paused when its stdout buffer fills.
    # communicate() drains the remaining bounded pipe after the child is killed.
    await process.communicate()


async def _run(
    command: list[str],
    *,
    timeout_seconds: float,
    stdout_limit: int = _MAX_PROBE_OUTPUT_BYTES,
    overflow_status: int = 415,
    overflow_message: str = "Unsupported audio file",
    output_path: str | None = None,
) -> tuple[int, bytes]:
    if output_path is not None:
        await _write_input(Path(output_path), b"")
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=_READ_CHUNK_BYTES,
        )
    except OSError as exc:
        raise SpeechError(503, "Audio inspection is unavailable") from exc

    output = bytearray()
    output_size = 0
    try:
        async with asyncio.timeout(timeout_seconds):
            if process.stdout is None:
                raise SpeechError(503, "Audio inspection is unavailable")
            while True:
                # Read at most one byte beyond the remaining budget. Do not
                # accumulate data past the configured hard output limit.
                chunk = await process.stdout.read(
                    min(_READ_CHUNK_BYTES, stdout_limit - output_size + 1)
                )
                if not chunk:
                    break
                if output_size + len(chunk) > stdout_limit:
                    raise SpeechError(overflow_status, overflow_message)
                output_size += len(chunk)
                if output_path is None:
                    output.extend(chunk)
                else:
                    await _write_input(Path(output_path), chunk, append=True)
            returncode = await process.wait()
    except TimeoutError:
        await _terminate(process)
        raise SpeechError(422, "Recording could not be inspected") from None
    except BaseException:
        # Includes cancellation and output overflow. Never abandon a child
        # that is still decoding, including when the HTTP client disconnects.
        await _terminate(process)
        raise
    return returncode, bytes(output)


async def _probe(path: str, filename: str) -> dict[str, Any]:
    returncode, stdout = await _run(
        [
            _tool("ffprobe"),
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            *_input_format_args(filename),
            "-print_format",
            "json",
            "-show_entries",
            "stream=codec_type,codec_name,channels,sample_rate:stream_disposition=attached_pic",
            "-i",
            path,
        ],
        timeout_seconds=settings.STT_MEDIA_INSPECTION_SECONDS,
    )
    if returncode != 0:
        raise SpeechError(415, "Unsupported audio file")
    try:
        payload = json.loads(stdout)
    except (ValueError, UnicodeError) as exc:
        raise SpeechError(415, "Unsupported audio file") from exc
    if not isinstance(payload, dict):
        raise SpeechError(415, "Unsupported audio file")
    return payload


def _is_attached_picture(stream: dict[str, Any]) -> bool:
    disposition = stream.get("disposition")
    return isinstance(disposition, dict) and disposition.get("attached_pic") == 1


def _audio_streams(streams: list[Any]) -> list[dict[str, Any]]:
    audio: list[dict[str, Any]] = []
    for stream in streams:
        if not isinstance(stream, dict):
            raise SpeechError(415, "Unsupported audio file")
        stream_type = stream.get("codec_type")
        if stream_type == "audio":
            audio.append(stream)
        elif stream_type == "video" and not _is_attached_picture(stream):
            raise SpeechError(415, "Exactly one audio stream is required")
    return audio


def _validate_stream(payload: dict[str, Any]) -> tuple[str, int, int]:
    streams = payload.get("streams")
    if not isinstance(streams, list):
        raise SpeechError(415, "Unsupported audio file")

    audio_streams = _audio_streams(streams)
    if len(audio_streams) != 1:
        raise SpeechError(415, "Exactly one audio stream is required")
    stream = audio_streams[0]
    codec = str(stream.get("codec_name") or "").lower()
    if codec not in _ALLOWED_CODECS:
        raise SpeechError(415, "Unsupported audio codec")
    channels = _as_int(stream.get("channels"))
    if not 1 <= channels <= settings.STT_MAX_CHANNELS:
        raise SpeechError(415, "Unsupported audio channel layout")
    sample_rate = _as_int(stream.get("sample_rate"))
    if not settings.STT_MIN_SAMPLE_RATE <= sample_rate <= settings.STT_MAX_SAMPLE_RATE:
        raise SpeechError(415, "Unsupported audio sample rate")
    return codec, channels, sample_rate


def _pcm_budget(max_duration_seconds: float, max_normalized_bytes: int) -> tuple[int, int, str]:
    """Bound output by both decoded duration and final WAV byte size."""
    duration_frames = math.floor(
        (max_duration_seconds + _DURATION_TOLERANCE_SECONDS) * _DECODE_SAMPLE_RATE
    )
    size_frames = (max_normalized_bytes - _WAV_HEADER_BYTES) // _FRAME_BYTES
    if size_frames < 1:
        raise SpeechError(413, "Normalized recording is too large")
    if duration_frames <= size_frames:
        return duration_frames * _FRAME_BYTES, 422, "Recording is too long"
    return size_frames * _FRAME_BYTES, 413, "Normalized recording is too large"


def _pcm_to_wav(pcm: bytes) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as decoded:
        decoded.setnchannels(_DECODE_CHANNELS)
        decoded.setsampwidth(_SAMPLE_WIDTH)
        decoded.setframerate(_DECODE_SAMPLE_RATE)
        decoded.writeframes(pcm)
    return output.getvalue()


async def _decode_normalized(
    path: str,
    filename: str,
    *,
    max_duration_seconds: float,
    max_normalized_bytes: int,
) -> tuple[float, bytes, bytes]:
    budget, overflow_status, overflow_message = _pcm_budget(
        max_duration_seconds, max_normalized_bytes
    )
    # The pipe enforces the actual sample count; a timestamp-based -t cap
    # could silently truncate a recording with misleading timestamps.
    returncode, pcm = await _run(
        [
            _tool("ffmpeg"),
            "-v",
            "error",
            "-nostdin",
            "-xerror",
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
            "-sn",
            "-dn",
            "-filter_threads",
            "1",
            "-ac",
            str(_DECODE_CHANNELS),
            "-ar",
            str(_DECODE_SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            "-threads",
            "1",
            "-f",
            "s16le",
            "pipe:1",
        ],
        timeout_seconds=settings.STT_MEDIA_INSPECTION_SECONDS,
        stdout_limit=budget,
        overflow_status=overflow_status,
        overflow_message=overflow_message,
    )
    if returncode != 0:
        raise SpeechError(415, "Unsupported audio file")
    if not pcm or len(pcm) % _FRAME_BYTES:
        raise SpeechError(422, "Recording duration could not be determined")
    duration = (len(pcm) // _FRAME_BYTES) / _DECODE_SAMPLE_RATE
    if duration > max_duration_seconds + _DURATION_TOLERANCE_SECONDS:
        raise SpeechError(422, "Recording is too long")
    normalized = _pcm_to_wav(pcm)
    if len(normalized) > max_normalized_bytes:
        raise SpeechError(413, "Normalized recording is too large")
    return duration, normalized, pcm


async def _write_input(path: Path, audio: bytes, *, append: bool = False) -> None:
    # Let an in-flight disk write finish before TemporaryDirectory cleans up
    # on cancellation. Otherwise the worker thread may race directory removal.
    def write() -> None:
        with path.open("ab" if append else "wb") as handle:
            handle.write(audio)

    task = asyncio.create_task(asyncio.to_thread(write))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        with contextlib.suppress(OSError):
            await task
        raise


async def remux_to_file(input_path: str, filename: str, output_path: str) -> bool:
    """Remux concatenated media into a playable container; False on failure."""
    suffix = _suffix(filename)
    container = {
        "webm": "webm",
        "m4a": "mp4",
        "mp4": "mp4",
        "ogg": "ogg",
        "oga": "ogg",
        "wav": "wav",
        "mp3": "mp3",
        "flac": "flac",
        "aac": "adts",
    }.get(suffix)
    if container is None:
        return False
    command = [
        _tool("ffmpeg"),
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-protocol_whitelist",
        "file",
        *_input_format_args(filename),
        "-i",
        input_path,
        "-map",
        "0:a:0",
        "-c",
        "copy",
        "-f",
        container,
        "-y",
        output_path,
    ]
    try:
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return False
    try:
        async with asyncio.timeout(settings.STT_MEDIA_INSPECTION_SECONDS):
            returncode = await process.wait()
    except TimeoutError:
        await _terminate(process)
        return False
    except BaseException:
        await _terminate(process)
        raise
    return returncode == 0


async def prepare_pcm_file(
    input_path: str,
    filename: str,
    output_path: str,
    *,
    max_duration_seconds: float,
    max_pcm_bytes: int,
) -> float:
    """Decode one validated container to a bounded raw PCM file on disk."""
    payload = await _probe(input_path, filename)
    _validate_stream(payload)
    command = [
        _tool("ffmpeg"),
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-protocol_whitelist",
        "file",
        *_input_format_args(filename),
        "-threads",
        "1",
        "-i",
        input_path,
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        "-filter_threads",
        "1",
        "-ac",
        "1",
        "-ar",
        str(_DECODE_SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        "-threads",
        "1",
        "-f",
        "s16le",
        "pipe:1",
    ]
    budget, status, message = _pcm_budget(max_duration_seconds, max_pcm_bytes + _WAV_HEADER_BYTES)
    returncode, _ = await _run(
        command,
        timeout_seconds=settings.STT_MEDIA_INSPECTION_SECONDS,
        stdout_limit=budget,
        overflow_status=status,
        overflow_message=message,
        output_path=output_path,
    )
    if returncode != 0:
        raise SpeechError(415, "Unsupported audio file")
    size = await asyncio.to_thread(lambda: Path(output_path).stat().st_size)
    if size > max_pcm_bytes:
        raise SpeechError(413, "Decoded recording is too large")
    if size % _FRAME_BYTES:
        raise SpeechError(422, "Recording duration could not be determined")
    duration = (size // _FRAME_BYTES) / _DECODE_SAMPLE_RATE
    if duration > max_duration_seconds + _DURATION_TOLERANCE_SECONDS:
        raise SpeechError(422, "Recording is too long")
    return duration


def iter_pcm_windows(
    path: str,
    *,
    window_seconds: float,
    overlap_seconds: float,
    sample_rate: int = _DECODE_SAMPLE_RATE,
) -> Any:
    """Yield bounded PCM windows with sample-based overlap and absolute offsets."""
    window_bytes = max(_FRAME_BYTES, int(window_seconds * sample_rate) * _FRAME_BYTES)
    overlap_bytes = max(0, int(overlap_seconds * sample_rate) * _FRAME_BYTES)
    step_bytes = max(_FRAME_BYTES, window_bytes - overlap_bytes)
    offset_bytes = 0
    with open(path, "rb") as handle:
        while True:
            handle.seek(offset_bytes)
            data = handle.read(window_bytes)
            if not data:
                break
            yield data, (offset_bytes // _FRAME_BYTES) * 1000 // sample_rate
            if len(data) < window_bytes:
                break
            offset_bytes += step_bytes


async def inspect_audio(
    audio: bytes,
    filename: str,
    *,
    max_audio_bytes: int | None = None,
    max_duration_seconds: float | None = None,
    max_normalized_bytes: int | None = None,
) -> AudioInfo:
    """Inspect exactly one supported audio stream and normalize it to WAV."""
    audio_limit = settings.STT_MAX_AUDIO_BYTES if max_audio_bytes is None else max_audio_bytes
    duration_limit = (
        settings.STT_MAX_DURATION_SECONDS if max_duration_seconds is None else max_duration_seconds
    )
    normalized_limit = (
        settings.STT_MAX_NORMALIZED_BYTES if max_normalized_bytes is None else max_normalized_bytes
    )
    if not audio:
        raise SpeechError(422, "Recording is empty")
    if len(audio) > audio_limit:
        raise SpeechError(413, "Recording is too large")
    suffix = _suffix(filename)
    try:
        with tempfile.TemporaryDirectory(prefix="stt-") as directory:
            path = Path(directory) / f"input.{suffix}"
            await _write_input(path, audio)
            payload = await _probe(str(path), filename)
            codec, channels, sample_rate = _validate_stream(payload)
            duration, normalized, pcm = await _decode_normalized(
                str(path),
                filename,
                max_duration_seconds=duration_limit,
                max_normalized_bytes=normalized_limit,
            )
    except OSError as exc:
        raise SpeechError(503, "Audio inspection is unavailable") from exc

    return AudioInfo(
        duration_seconds=duration,
        codec=codec,
        channels=channels,
        sample_rate=sample_rate,
        normalized_audio=normalized,
        normalized_pcm=pcm,
    )
