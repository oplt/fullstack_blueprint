"""Interactive live transcription protocol helpers.

MediaRecorder chunks are not independently decodable. The server therefore
accumulates chunks and runs a provisional transcription at a bounded cadence,
then a final transcription when the client finalizes the session. Durable audio
persistence is handled separately by the segment upload endpoint.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

from backend.core.config import settings
from backend.modules.ai.speech.media import inspect_audio
from backend.modules.ai.speech.provider import ConfigurableSpeechProvider, SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse

_LIVE_FILENAME = "live.webm"


@dataclass(slots=True)
class LiveSession:
    session_id: str
    user_id: str
    language: str | None = None
    audio: bytearray = field(default_factory=bytearray)
    revision: int = 0
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def append(self, chunk: bytes) -> int:
        self.audio.extend(chunk)
        return len(self.audio)

    def reset(self) -> None:
        self.audio.clear()
        self.revision = 0

    @property
    def bytes(self) -> bytes:
        return bytes(self.audio)


def should_flush(bytes_since_flush: int) -> bool:
    # 16 kHz mono s16le is the normalized target; the browser sends compressed
    # audio, so this is a conservative cadence trigger rather than a size cap.
    target = int(settings.STT_STREAM_CHUNK_SECONDS * 16_000 * 2)
    return bytes_since_flush >= target


async def transcribe_live(session: LiveSession, *, final: bool) -> TranscriptionResponse:
    if not session.audio:
        raise SpeechError(422, "No audio was received")
    info = await inspect_audio(session.bytes, _LIVE_FILENAME)
    result = await ConfigurableSpeechProvider().transcribe(
        info.normalized_audio,
        "live.wav",
        "audio/wav",
        pcm=info.normalized_pcm or None,
    )
    session.revision += 1
    return result.model_copy(
        update={
            "status": "final" if final else "partial",
            "revision": session.revision,
            "duration_ms": round(info.duration_seconds * 1000),
        }
    )


def event(event_type: str, payload: dict) -> str:
    return json.dumps({"type": event_type, **payload}, ensure_ascii=False)
