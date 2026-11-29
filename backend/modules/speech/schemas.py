"""Public API schemas for the persistent speech module."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SpeechMode = Literal["dictation", "chat", "meeting"]
SpeechStatus = Literal[
    "initialized",
    "recording",
    "finalized",
    "transcribing",
    "completed",
    "failed",
    "deleted",
]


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
    created_by_user_id: str | None = None
    created_at: datetime
    segments: list[SegmentResponse] = Field(default_factory=list)


class TranscriptPatch(BaseModel):
    text: str = Field(min_length=0, max_length=200_000)
    language: str | None = Field(default=None, max_length=16)


class RecordingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    mode: str
    source: str
    status: str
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


class RecordingAudioResponse(BaseModel):
    recording_id: str
    url: str
    expires_in: int
