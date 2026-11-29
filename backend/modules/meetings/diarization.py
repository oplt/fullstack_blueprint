"""Speaker diarization port.

Diarization answers *who spoke when* using anonymous labels. It never assigns
real identities automatically; users map labels to participants.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

from backend.core.config import settings
from backend.modules.ai.speech.provider import SpeechError, SpeechErrorKind

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SpeakerTurn:
    speaker_label: str
    start_ms: int
    end_ms: int


class DiarizationProvider(Protocol):
    async def diarize(
        self, *, audio_path: str, language: str | None = None
    ) -> list[SpeakerTurn]: ...


class NullDiarizationProvider:
    """No diarization. Segments remain speaker-agnostic until a user assigns."""

    async def diarize(self, *, audio_path: str, language: str | None = None) -> list[SpeakerTurn]:
        del audio_path, language
        return []


class PyannoteDiarizationProvider:
    """Optional local pyannote.audio pipeline.

    pyannote is an optional dependency. When it is missing the caller receives a
    clear unavailable error instead of silently producing wrong speaker labels.
    """

    async def diarize(self, *, audio_path: str, language: str | None = None) -> list[SpeakerTurn]:
        del language
        try:
            from pyannote.audio import Pipeline  # noqa: PLC0415 - optional dependency
        except ImportError as exc:
            raise SpeechError(
                503,
                "Diarization provider is not installed",
                kind=SpeechErrorKind.CONFIGURATION,
            ) from exc
        try:
            pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-community-1")
            annotation = pipeline(audio_path)
            return [
                SpeakerTurn(
                    speaker_label=f"Speaker {speaker}",
                    start_ms=int(turn.start * 1000),
                    end_ms=int(turn.end * 1000),
                )
                for turn, _, speaker in annotation.itertracks(yield_label=True)
            ]
        except Exception as exc:
            logger.warning("Diarization failed: %s", type(exc).__name__)
            raise SpeechError(502, "Diarization failed", kind=SpeechErrorKind.PROVIDER) from exc


def get_diarization_provider() -> DiarizationProvider:
    if settings.MEETINGS_DIARIZATION_PROVIDER == "pyannote":
        return PyannoteDiarizationProvider()
    return NullDiarizationProvider()


def assign_speakers(segments: list[dict], turns: list[SpeakerTurn]) -> list[dict]:
    """Assign each segment the speaker with the greatest overlap."""
    if not turns:
        return segments
    for segment in segments:
        start = int(segment.get("start_ms") or 0)
        end = int(segment.get("end_ms") or start)
        best_label = None
        best_overlap = 0
        for turn in turns:
            overlap = max(0, min(end, turn.end_ms) - max(start, turn.start_ms))
            if overlap > best_overlap:
                best_overlap = overlap
                best_label = turn.speaker_label
        if best_label:
            segment["speaker_id"] = best_label
    return segments
