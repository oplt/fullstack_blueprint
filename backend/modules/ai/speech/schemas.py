"""Provider-independent speech transcription response contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class TranscriptionWord(BaseModel):
    text: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    probability: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def validate_timestamps(self) -> TranscriptionWord:
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms must be greater than or equal to start_ms")
        return self


class TranscriptionSegment(BaseModel):
    id: str | None = None
    text: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    speaker_id: str | None = None
    language: str | None = None
    avg_logprob: float | None = None
    no_speech_probability: float | None = Field(default=None, ge=0, le=1)
    words: list[TranscriptionWord] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_timestamps(self) -> TranscriptionSegment:
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms must be greater than or equal to start_ms")
        return self


class TranscriptionResponse(BaseModel):
    """Final or provisional text with optional provider and recording metadata.

    The original text/provider/model contract remains valid. Unknown metadata
    is represented by None, and unavailable segment/word data by empty lists.
    All timestamps are milliseconds relative to the start of the recording.
    """

    text: str
    provider: str
    model: str
    language: str | None = None
    language_probability: float | None = Field(default=None, ge=0, le=1)
    duration_ms: int | None = Field(default=None, ge=0)
    processing_ms: int | None = Field(default=None, ge=0)
    recording_id: str | None = None
    transcript_id: str | None = None
    status: Literal["partial", "final"] = "final"
    revision: int | None = Field(default=None, ge=1)
    segments: list[TranscriptionSegment] = Field(default_factory=list)
