"""Public API schemas for the persistent speech module."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SpeechMode = Literal["dictation", "chat", "note", "meeting"]
SpeechStatus = Literal[
    "initialized",
    "recording",
    "finalized",
    "transcribing",
    "completed",
    "failed",
    "deleted",
]


class TranscriptionWord(BaseModel):
    """Word-level timestamp from a provider that supports it."""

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
    """Timestamped transcript segment; empty words means unavailable."""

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

    Unknown metadata is represented by None and unavailable segment/word data by
    empty lists. Timestamps are milliseconds relative to recording start.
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


class RecordingCreate(BaseModel):
    mode: SpeechMode = "dictation"
    source: str = Field(default="upload", max_length=24)
    title: str | None = Field(default=None, max_length=255)
    project_id: str | None = Field(default=None, max_length=128)
    conversation_id: str | None = Field(default=None, max_length=64)
    retention: Literal["standard", "private", "temporary"] = "standard"
    metadata: dict = Field(default_factory=dict)


class AudioAssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    track_id: str
    sequence: int
    content_type: str
    codec: str | None = None
    channels: int | None = None
    sample_rate: int | None = None
    size_bytes: int
    duration_ms: int | None = None
    sha256: str
    created_at: datetime


class SegmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sequence: int
    start_ms: int
    end_ms: int
    text: str
    speaker_id: str | None = None
    language: str | None = None
    confidence: float | None = None
    words_json: list = Field(default_factory=list)


class TranscriptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    recording_id: str
    version: int
    kind: str
    status: str
    text: str
    language: str | None = None
    provider: str | None = None
    model: str | None = None
    revision: int
    processing_ms: int | None = None
    parent_transcript_id: str | None = None
    created_by_user_id: str | None = None
    created_at: datetime
    segments: list[SegmentResponse] = Field(default_factory=list)


class TranscriptSegmentEdit(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=20_000)
    speaker_id: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    confidence: float | None = Field(default=None, ge=0, le=1)
    words: list[dict] = Field(default_factory=list)


class TranscriptPatch(BaseModel):
    text: str | None = Field(default=None, min_length=0, max_length=200_000)
    language: str | None = Field(default=None, max_length=16)
    segments: list[TranscriptSegmentEdit] | None = Field(default=None, max_length=10_000)

    @model_validator(mode="after")
    def require_content(self) -> TranscriptPatch:
        if self.text is None and not self.segments:
            raise ValueError("text or segments are required")
        return self


class RecordingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    mode: str
    source: str
    status: str
    organization_id: str | None = None
    title: str | None = None
    language: str | None = None
    duration_ms: int | None = None
    project_id: str | None = None
    conversation_id: str | None = None
    retention: str
    error_code: str | None = None
    created_at: datetime
    updated_at: datetime


class RecordingDetail(RecordingResponse):
    assets: list[AudioAssetResponse] = Field(default_factory=list)
    transcripts: list[TranscriptResponse] = Field(default_factory=list)


class RecordingListResponse(BaseModel):
    items: list[RecordingResponse]
    total: int


class SegmentUploadResponse(BaseModel):
    recording_id: str
    asset_id: str
    sequence: int
    track_id: str
    size_bytes: int


class FinalizeResponse(BaseModel):
    recording: RecordingResponse
    transcript: TranscriptResponse | None = None
    job_id: str | None = None
    job_status: str | None = None


class LiveSessionCreate(BaseModel):
    mode: SpeechMode = "dictation"
    recording_id: str | None = Field(default=None, max_length=64)
    processing_policy: Literal["local_only", "hybrid", "cloud_allowed"] | None = None


class LiveSessionResponse(BaseModel):
    session_id: str
    websocket_path: str
    expires_in: int


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    recording_id: str
    job_type: str
    status: str
    attempts: int
    error_code: str | None = None
    result_json: dict = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RecordingAudioResponse(BaseModel):
    recording_id: str
    url: str
    expires_in: int
