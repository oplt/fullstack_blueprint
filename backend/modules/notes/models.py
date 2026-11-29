"""Voice notes: captured ideas with versioned transformations."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from backend.core.db.base import Base
from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column


def _uuid() -> str:
    return str(uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class VoiceNote(Base):
    __tablename__ = "voice_notes"
    __table_args__ = (
        Index("ix_voice_notes_user_created", "user_id", "created_at"),
        Index("ix_voice_notes_org_created", "organization_id", "created_at"),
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
    recording_id: Mapped[str | None] = mapped_column(
        ForeignKey("speech_recordings.id", ondelete="SET NULL"), nullable=True
    )
    transcript_id: Mapped[str | None] = mapped_column(
        ForeignKey("speech_transcripts.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), default="Untitled note")
    body: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(32), default="idea")
    tags_json: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VoiceNoteVersion(Base):
    __tablename__ = "voice_note_versions"
    __table_args__ = (
        UniqueConstraint("note_id", "version", name="uq_voice_note_versions_version"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=_uuid)
    note_id: Mapped[str] = mapped_column(
        ForeignKey("voice_notes.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(24), default="original")
    content: Mapped[str] = mapped_column(Text, default="")
    created_by_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
