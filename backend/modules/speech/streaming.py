"""Bounded PCM live transcription sessions.

Browser AudioWorklet frames are signed 16-bit little-endian mono PCM at 16 kHz.
The server keeps a bounded ring buffer, recognizes fixed windows with a small
sample overlap, and reconciles finalized windows into one session transcript.
No compressed-byte headers or arbitrary compressed tails are reused.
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
from backend.core.processing_policy import (
    PolicyViolation,
    ensure_audio_allowed,
    parse_policy,
    resolve_policy,
    stt_engine_is_remote,
    use_policy,
)
from backend.modules.speech.engine import TranscriptionEngine
from backend.modules.speech.provider import SpeechError, live_supported
from backend.modules.speech.schemas import (
    TranscriptionResponse,
    TranscriptionSegment,
)

logger = logging.getLogger(__name__)
_LIVE_SESSION_PREFIX = "speech:live:session:"
_LIVE_CONNECTION_PREFIX = "speech:live:connections:"
SAMPLE_RATE = 16_000
SAMPLE_WIDTH = 2


@dataclass(slots=True)
class LiveSession:
    session_id: str
    user_id: str
    mode: str = "dictation"
    recording_id: str | None = None
    organization_id: str | None = None
    processing_policy: str = "cloud_allowed"
    pcm: bytearray = field(default_factory=bytearray)
    offset_samples: int = 0
    revision: int = 0
    last_sequence: int = -1
    pending_sequence: int | None = None
    finalized: bool = False
    finalized_text: str = ""
    provider: str = "faster_whisper"
    model: str = ""
    finalized_segments: list[TranscriptionSegment] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    last_activity: float = field(default_factory=time.monotonic)
    window_started_at: float = field(default_factory=time.monotonic)

    def append(self, pcm: bytes) -> None:
        if not pcm or len(pcm) % SAMPLE_WIDTH:
            raise SpeechError(422, "Invalid PCM frame")
        self.pcm.extend(pcm)
        self.last_activity = time.monotonic()

    @property
    def buffer_bytes(self) -> int:
        return len(self.pcm)

    def should_flush(self) -> bool:
        window_bytes = int(settings.STT_LIVE_WINDOW_SECONDS * SAMPLE_RATE * SAMPLE_WIDTH)
        elapsed = time.monotonic() - self.window_started_at
        return self.buffer_bytes >= window_bytes or (
            self.buffer_bytes > 0 and elapsed >= settings.STT_LIVE_WINDOW_SECONDS
        )

    def accept_sequence(self, sequence: int) -> bool:
        if sequence <= self.last_sequence:
            return False
        self.last_sequence = sequence
        self.pending_sequence = None
        return True

    def reset(self) -> None:
        self.pcm.clear()
        self.offset_samples = 0
        self.revision = 0
        self.last_sequence = -1
        self.pending_sequence = None
        self.finalized = False
        self.finalized_text = ""
        self.finalized_segments = []
        self.window_started_at = time.monotonic()

    def state(self) -> dict:
        return {
            "offset_samples": self.offset_samples,
            "last_sequence": self.last_sequence,
            "revision": self.revision,
            "finalized": self.finalized,
            "finalized_text": self.finalized_text[-16_000:],
            "provider": self.provider,
            "model": self.model,
            "finalized_segments": [
                segment.model_dump(mode="json") for segment in self.finalized_segments[-500:]
            ],
        }

    def restore(self, state: dict) -> None:
        self.offset_samples = int(state.get("offset_samples") or 0)
        self.last_sequence = int(state.get("last_sequence", -1))
        self.finalized = bool(state.get("finalized", False))
        self.revision = int(state.get("revision") or 0)
        self.finalized_text = str(state.get("finalized_text") or "")
        self.provider = str(state.get("provider") or "faster_whisper")
        self.model = str(state.get("model") or "")
        self.finalized_segments = [
            TranscriptionSegment.model_validate(item)
            for item in state.get("finalized_segments") or []
        ]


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
    processing_policy: str | None = None,
) -> dict:
    if not settings.STT_LIVE_ENABLED or not live_supported():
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
    policy = resolve_policy(requested=processing_policy)
    payload = {
        "session_id": session_id,
        "user_id": user_id,
        "mode": mode,
        "recording_id": recording_id,
        "organization_id": organization_id,
        "processing_policy": policy.value,
        "sample_rate": SAMPLE_RATE,
        "channels": 1,
        "sample_format": "s16le",
        "state": {},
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


async def update_live_session_state(session_id: str, session: LiveSession) -> None:
    payload = await cache_get_json(_session_key(session_id))
    if not isinstance(payload, dict) or payload.get("user_id") != session.user_id:
        return
    payload["state"] = session.state()
    await cache_set_json(
        _session_key(session_id), payload, ttl_seconds=settings.STT_LIVE_SESSION_TTL_SECONDS
    )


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


def _combined_response(session: LiveSession, status: str) -> TranscriptionResponse:
    return TranscriptionResponse(
        text=session.finalized_text.strip(),
        provider=session.provider,
        model=session.model,
        duration_ms=(session.offset_samples + session.buffer_bytes // SAMPLE_WIDTH)
        * 1000
        // SAMPLE_RATE,
        status="final" if status == "final" else "partial",
        revision=max(1, session.revision),
        segments=list(session.finalized_segments),
    )


async def transcribe_live(session: LiveSession, *, final: bool) -> TranscriptionResponse:
    policy = parse_policy(session.processing_policy) or resolve_policy()
    try:
        ensure_audio_allowed(policy, remote=stt_engine_is_remote())
    except PolicyViolation as exc:
        raise SpeechError(409, str(exc)) from exc
    if session.finalized:
        return _combined_response(session, "final")
    if not session.pcm and not session.finalized_segments and not session.finalized_text:
        raise SpeechError(422, "No audio was received")
    if session.pcm:
        offset_ms = session.offset_samples * 1000 // SAMPLE_RATE
        with use_policy(policy):
            result = await TranscriptionEngine().transcribe_pcm(
                bytes(session.pcm),
                user_id=session.user_id,
                organization_id=session.organization_id,
                mode=session.mode,
                sample_rate=SAMPLE_RATE,
                quota_operation_id=f"live:{session.session_id}:{session.offset_samples}",
            )
        response = result.response
        session.provider = response.provider
        session.model = response.model
        adjusted = [
            segment.model_copy(
                update={
                    "start_ms": segment.start_ms + offset_ms,
                    "end_ms": segment.end_ms + offset_ms,
                    "words": [
                        word.model_copy(
                            update={
                                "start_ms": word.start_ms + offset_ms,
                                "end_ms": word.end_ms + offset_ms,
                            }
                        )
                        for word in segment.words
                    ],
                }
            )
            for segment in response.segments
        ]
        if adjusted:
            session.finalized_segments.extend(adjusted)
        if response.text.strip():
            session.finalized_text = " ".join(
                part for part in [session.finalized_text, response.text] if part.strip()
            ).strip()
        session.revision += 1
        if final:
            session.finalized = True
            session.offset_samples += len(session.pcm) // SAMPLE_WIDTH
            session.pcm.clear()
        else:
            overlap = int(settings.STT_LIVE_OVERLAP_SECONDS * SAMPLE_RATE) * SAMPLE_WIDTH
            keep = min(len(session.pcm), max(0, overlap))
            dropped_bytes = len(session.pcm) - keep
            if keep:
                del session.pcm[:dropped_bytes]
            else:
                session.pcm.clear()
            session.offset_samples += dropped_bytes // SAMPLE_WIDTH
            session.window_started_at = time.monotonic()
    elif final:
        session.finalized = True
    result = _combined_response(session, "final" if final else "partial")
    result.revision = max(1, session.revision)
    return result


def event(event_type: str, payload: dict) -> str:
    return json.dumps({"type": event_type, **payload}, ensure_ascii=False)
