"""Bounded live transcription sessions.

Compressed MediaRecorder chunks are not independently decodable, so the server
keeps a small rolling window with overlap instead of re-transcribing the entire
recording. Duration comes from wall-clock windows, never from compressed byte
counts. Sessions are server-generated and bound to an authorized user.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlparse
from uuid import uuid4

from backend.core.cache import cache_delete, cache_get_json, cache_set_json, get_redis_client
from backend.core.config import settings
from backend.modules.speech.engine import TranscriptionEngine
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import TranscriptionResponse

logger = logging.getLogger(__name__)
_LIVE_SESSION_PREFIX = "speech:live:session:"
_LIVE_CONNECTION_PREFIX = "speech:live:connections:"
_HEADER_BYTES = 4096


@dataclass(slots=True)
class LiveSession:
    session_id: str
    user_id: str
    mode: str = "dictation"
    recording_id: str | None = None
    organization_id: str | None = None
    header: bytes = b""
    window: bytearray = field(default_factory=bytearray)
    window_started_at: float = field(default_factory=time.monotonic)
    offset_ms: int = 0
    revision: int = 0
    frames: int = 0
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_activity: float = field(default_factory=time.monotonic)

    def append(self, chunk: bytes) -> None:
        if not self.header:
            self.header = bytes(chunk[:_HEADER_BYTES])
        self.window.extend(chunk)
        self.frames += 1
        self.last_activity = time.monotonic()

    @property
    def buffer_bytes(self) -> int:
        return len(self.window)

    def should_flush(self) -> bool:
        elapsed = time.monotonic() - self.window_started_at
        return elapsed >= settings.STT_LIVE_WINDOW_SECONDS or (
            self.buffer_bytes >= settings.STT_LIVE_MAX_BUFFER_BYTES
        )

    def accept_sequence(self, sequence: int) -> bool:
        """Reject duplicate/out-of-order frames without buffering them twice."""
        return sequence >= self.frames

    def media_bytes(self) -> bytes:
        if self.offset_ms == 0 or not self.header:
            return bytes(self.window)
        return self.header + bytes(self.window)

    def advance(self, *, duration_ms: int) -> None:
        overlap_ms = min(duration_ms, int(settings.STT_LIVE_OVERLAP_SECONDS * 1000))
        advance_ms = max(0, duration_ms - overlap_ms)
        self.offset_ms += advance_ms
        if self.window and duration_ms > 0:
            keep_ratio = min(
                1.0, settings.STT_LIVE_OVERLAP_SECONDS / max(1.0, settings.STT_LIVE_WINDOW_SECONDS)
            )
            keep = int(len(self.window) * keep_ratio)
            if keep > 0:
                del self.window[: max(0, len(self.window) - keep)]
            else:
                self.window.clear()
        self.window_started_at = time.monotonic()

    def reset(self) -> None:
        self.window.clear()
        self.header = b""
        self.offset_ms = 0
        self.revision = 0
        self.frames = 0
        self.window_started_at = time.monotonic()


def _connection_key(user_id: str) -> str:
    return f"{_LIVE_CONNECTION_PREFIX}{user_id}"


def _session_key(session_id: str) -> str:
    return f"{_LIVE_SESSION_PREFIX}{session_id}"


async def create_live_session(
    *,
    user_id: str,
    mode: str,
    recording_id: str | None,
    organization_id: str | None,
) -> dict:
    if not settings.STT_LIVE_ENABLED:
        raise SpeechError(404, "Live transcription is disabled")
    redis = get_redis_client()
    key = _connection_key(user_id)
    try:
        count = await redis.incr(key)
        await redis.expire(key, settings.STT_LIVE_SESSION_TTL_SECONDS)
    except Exception as exc:
        raise SpeechError(503, "Live transcription is unavailable") from exc
    if int(count) > settings.STT_LIVE_MAX_CONNECTIONS_PER_USER:
        await redis.decr(key)
        raise SpeechError(429, "Too many concurrent live transcription sessions")
    session_id = str(uuid4())
    payload = {
        "session_id": session_id,
        "user_id": user_id,
        "mode": mode,
        "recording_id": recording_id,
        "organization_id": organization_id,
        "created_at": datetime.now(UTC).isoformat(),
    }
    try:
        await cache_set_json(
            _session_key(session_id), payload, ttl_seconds=settings.STT_LIVE_SESSION_TTL_SECONDS
        )
    except Exception:
        await redis.decr(key)
        raise
    return payload


async def get_live_session(session_id: str, user_id: str) -> dict | None:
    payload = await cache_get_json(_session_key(session_id))
    if not isinstance(payload, dict) or payload.get("user_id") != user_id:
        return None
    return payload


async def release_live_session(session_id: str, user_id: str) -> None:
    await cache_delete(_session_key(session_id))
    try:
        key = _connection_key(user_id)
        redis = get_redis_client()
        remaining = await redis.decr(key)
        if int(remaining) <= 0:
            await redis.delete(key)
    except Exception:
        logger.warning("Live session connection counter release failed user=%s", user_id)


def origin_is_allowed(origin: str | None, host: str | None) -> bool:
    """Validate the Origin header for cookie-authenticated WebSockets."""
    if not origin:
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    allowed = {item.strip().rstrip("/") for item in settings.CORS_ALLOWED_ORIGINS if item.strip()}
    normalized = f"{parsed.scheme}://{parsed.netloc}"
    if allowed:
        return normalized in allowed
    if not host:
        return False
    return parsed.netloc.split(":")[0] == host.split(":")[0]


async def transcribe_live(session: LiveSession, *, final: bool) -> TranscriptionResponse:
    if not session.window:
        raise SpeechError(422, "No audio was received")
    audio = session.media_bytes()
    result = await TranscriptionEngine().transcribe_bytes(
        audio,
        "live.webm",
        "audio/webm",
        user_id=session.user_id,
        organization_id=session.organization_id,
        mode=session.mode,
    )
    session.revision += 1
    segments = [
        segment.model_copy(
            update={
                "start_ms": segment.start_ms + session.offset_ms,
                "end_ms": segment.end_ms + session.offset_ms,
            }
        )
        for segment in result.response.segments
    ]
    response = result.response.model_copy(
        update={
            "status": "final" if final else "partial",
            "revision": session.revision,
            "duration_ms": session.offset_ms + (result.response.duration_ms or 0),
            "segments": segments,
        }
    )
    if not final:
        session.advance(duration_ms=result.response.duration_ms or 0)
    return response


def event(event_type: str, payload: dict) -> str:
    return json.dumps({"type": event_type, **payload}, ensure_ascii=False)
