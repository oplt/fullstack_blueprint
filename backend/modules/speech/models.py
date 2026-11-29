"""Persistent domain model for recordings, audio assets, transcripts and jobs.

Audio bytes never live in PostgreSQL. Rows hold object-storage keys plus the
metadata needed for authorization, recovery and transcript versioning.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.core.db.base import Base


def _uuid() -> str:
    return str(uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class SpeechRecording(Base):
    """Lifecycle and ownership of one recording.

    ``mode`` separates dictation, voice notes and meetings so quotas and
    ingestion limits can differ. ``conversation_id`` links a transcript to the
    AI conversation it was dictated into, giving voice messages provenance.
    """

    __tablename__ = "speech_recordings"
    __table_args__ = (
        Index("ix_speech_recordings_user_created", "user_id", "created_at"),
        Index("ix_speech_recordings_org_created", "organization_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    conversation_id: Mapped[str | None] = mapped_column(
        ForeignKey("ai_conversations.id", ondelete="SET NULL"), nullable=True
    )
    mode: Mapped[str] = mapped_column(String(24), default="dictation")
    source: Mapped[str] = mapped_column(String(24), default="upload")
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="initialized")
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retention: Mapped[str] = mapped_column(String(24), default="standard")
    total_audio_bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    transcript_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SpeechAudioAsset(Base):
    """One stored audio chunk or track belonging to a recording."""

    __tablename__ = "speech_audio_assets"
    __table_args__ = (
        UniqueConstraint(
            "recording_id",
            "track_id",
            "sequence",
            name="uq_speech_audio_assets_track_sequence",
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    recording_id: Mapped[str] = mapped_column(
        ForeignKey("speech_recordings.id", ondelete="CASCADE"), index=True
    )
    track_id: Mapped[str] = mapped_column(String(64), default="track-0")
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    object_key: Mapped[str] = mapped_column(String(1024))
    content_type: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    channels: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sample_rate: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64))
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_original: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SpeechTranscript(Base):
    """A versioned transcript.

    ``kind`` distinguishes the original machine transcript, a revised machine
    transcript and a user edit so a two-pass pipeline never overwrites text the
    user has already changed.
    """

    __tablename__ = "speech_transcripts"
    __table_args__ = (
        UniqueConstraint("recording_id", "version", name="uq_speech_transcripts_version"),
        Index("ix_speech_transcripts_recording_kind", "recording_id", "kind"),
        Index("ix_speech_transcripts_parent", "parent_transcript_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    recording_id: Mapped[str] = mapped_column(
        ForeignKey("speech_recordings.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(24), default="original")
    status: Mapped[str] = mapped_column(String(16), default="final")
    text: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    processing_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    parent_transcript_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class SpeechSegment(Base):
    """Timestamped transcript segment with optional speaker attribution."""

    __tablename__ = "speech_segments"
    __table_args__ = (
        UniqueConstraint("transcript_id", "sequence", name="uq_speech_segments_sequence"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    transcript_id: Mapped[str] = mapped_column(
        ForeignKey("speech_transcripts.id", ondelete="CASCADE"), index=True
    )
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    start_ms: Mapped[int] = mapped_column(Integer, default=0)
    end_ms: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    speaker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    words_json: Mapped[list] = mapped_column(JSON, default=list)


class SpeechJob(Base):
    """Processing state and idempotency scoped to one recording operation."""

    __tablename__ = "speech_jobs"
    __table_args__ = (
        UniqueConstraint(
            "recording_id",
            "job_type",
            "idempotency_key",
            name="uq_speech_jobs_recording_operation_key",
        ),
        Index("ix_speech_jobs_claim", "status", "lease_expires_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    recording_id: Mapped[str] = mapped_column(
        ForeignKey("speech_recordings.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    organization_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    job_type: Mapped[str] = mapped_column(String(32), default="transcribe")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    idempotency_key: Mapped[str] = mapped_column(String(128))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    parent_transcript_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SpeechDeletionTarget(Base):
    """Durable object-storage deletion target.

    Database references can be removed only after the target is persisted, so a
    storage outage cannot silently orphan audio.
    """

    __tablename__ = "speech_deletion_targets"
    __table_args__ = (Index("ix_speech_deletion_targets_due", "status", "next_attempt_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    recording_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    object_key: Mapped[str] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
