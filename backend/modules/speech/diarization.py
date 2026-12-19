"""Speaker diarization port.

Diarization answers *who spoke when* using anonymous labels. It never assigns
real identities automatically; users map labels to participants.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

from backend.core.config import settings
from backend.modules.speech.provider import SpeechError, SpeechErrorKind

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
        return await asyncio.to_thread(self._diarize, audio_path)

    @staticmethod
    def _diarize(audio_path: str) -> list[SpeakerTurn]:
        from importlib import import_module  # noqa: PLC0415 - optional dependency

        try:
            pipeline_cls = import_module("pyannote.audio").Pipeline
        except ImportError as exc:
            raise SpeechError(
                503,
                "Diarization provider is not installed",
                kind=SpeechErrorKind.CONFIGURATION,
            ) from exc
        try:
            pipeline = pipeline_cls.from_pretrained("pyannote/speaker-diarization-community-1")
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
    """Assign each segment the speaker with the greatest overlap.

    Uses a sorted interval sweep so cost is O((segments + turns) log turns)
    instead of comparing every segment with every turn. Overlapping speakers are
    resolved by maximum overlap, not first match.
    """
    if not turns:
        return segments
    ordered_turns = sorted(turns, key=lambda turn: (turn.start_ms, turn.end_ms))
    indexed = sorted(
        enumerate(segments),
        key=lambda item: (int(item[1].get("start_ms") or 0), item[0]),
    )
    cursor = 0
    for _index, segment in indexed:
        start = int(segment.get("start_ms") or 0)
        end = int(segment.get("end_ms") or start)
        while cursor < len(ordered_turns) and ordered_turns[cursor].end_ms <= start:
            cursor += 1
        best_label = None
        best_overlap = 0
        scan = cursor
        while scan < len(ordered_turns) and ordered_turns[scan].start_ms < end:
            turn = ordered_turns[scan]
            overlap = max(0, min(end, turn.end_ms) - max(start, turn.start_ms))
            if overlap > best_overlap:
                best_overlap = overlap
                best_label = turn.speaker_label
            scan += 1
        if best_label:
            segment["speaker_id"] = best_label
    return segments
