"""Speech mode configuration and validation.

Dictation and meetings have different ingestion and quota needs. Keeping the
limits in one place lets the API, media pipeline and background jobs agree.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from backend.core.config import settings

DICTATION_MODES = frozenset({"dictation", "chat", "note"})
MEETING_MODES = frozenset({"meeting"})
SUPPORTED_MODES = DICTATION_MODES | MEETING_MODES
SUPPORTED_SOURCES = frozenset({"upload", "microphone", "meeting", "import"})
RETENTION_POLICIES = frozenset({"standard", "private", "temporary"})
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SpeechModeLimits:
    mode: str
    max_audio_bytes: int
    max_duration_seconds: float
    max_normalized_bytes: int
    daily_user_seconds: int
    daily_org_seconds: int


def normalize_mode(mode: str | None) -> str:
    value = (mode or "dictation").strip().lower()
    if value not in SUPPORTED_MODES:
        raise ValueError(f"Unsupported speech mode: {value}")
    return value


def mode_limits(mode: str | None) -> SpeechModeLimits:
    normalized = normalize_mode(mode)
    if normalized in MEETING_MODES:
        return SpeechModeLimits(
            mode=normalized,
            max_audio_bytes=settings.STT_MEETING_MAX_AUDIO_BYTES,
            max_duration_seconds=settings.STT_MEETING_MAX_DURATION_SECONDS,
            max_normalized_bytes=max(
                settings.STT_MAX_NORMALIZED_BYTES,
                settings.STT_MEETING_MAX_AUDIO_BYTES // 4,
            ),
            daily_user_seconds=settings.stt_daily_audio_limit("meeting"),
            daily_org_seconds=settings.stt_org_audio_limit("meeting"),
        )
    return SpeechModeLimits(
        mode=normalized,
        max_audio_bytes=settings.STT_MAX_AUDIO_BYTES,
        max_duration_seconds=settings.STT_MAX_DURATION_SECONDS,
        max_normalized_bytes=settings.STT_MAX_NORMALIZED_BYTES,
        daily_user_seconds=settings.stt_daily_audio_limit("dictation"),
        daily_org_seconds=settings.stt_org_audio_limit("dictation"),
    )


def validate_speech_config() -> None:
    """Fail fast on impossible ingestion combinations."""
    for mode in SUPPORTED_MODES:
        limits = mode_limits(mode)
        if limits.max_audio_bytes <= 0 or limits.max_duration_seconds <= 0:
            raise ValueError(f"Invalid audio limits for speech mode {mode}")
    if settings.STT_ENABLED and settings.STT_LOCAL_WORKERS < 1:
        raise ValueError("STT_LOCAL_WORKERS must be at least 1")
    if settings.STT_ENGINE == "faster_whisper" and settings.STT_PROVIDER in {
        "openai",
        "deepseek",
    }:
        logger.warning(
            "Conflicting speech configuration: STT_ENGINE=faster_whisper is "
            "authoritative; legacy STT_PROVIDER=%s is ignored",
            settings.STT_PROVIDER,
        )
