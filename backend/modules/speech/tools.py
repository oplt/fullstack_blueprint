"""Module-owned speech-reading tools for the shared tool registry."""

from __future__ import annotations

from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
)


class ListRecordingsInput(BaseModel):
    limit: int = Field(default=20, ge=1, le=50)


class TranscriptInput(BaseModel):
    transcript_id: str = Field(min_length=1, max_length=64)


class RecordingListOutput(BaseModel):
    recordings: list[dict]


class TranscriptOutput(BaseModel):
    transcript_id: str
    recording_id: str
    text: str
    language: str | None = None
    segments: list[dict] = Field(default_factory=list)


async def _speech_repo(_context: ToolExecutionContext):
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.speech.repository import SpeechRepository  # noqa: PLC0415

    if not settings.STT_ENABLED:
        raise ToolExecutionDenied("Speech is disabled")
    return SessionLocal(), SpeechRepository


async def list_recordings(payload: ListRecordingsInput, _context):
    db, repo_cls = await _speech_repo(_context)
    try:
        organization_id = _context.tenant_id if _context.tenant_id != _context.user_id else None
        rows, _total = await repo_cls(db).list_recordings(
            _context.user_id,
            limit=payload.limit,
            offset=0,
            organization_id=organization_id,
        )
        return RecordingListOutput(
            recordings=[
                {
                    "id": row.id,
                    "mode": row.mode,
                    "status": row.status,
                    "title": row.title,
                    "language": row.language,
                    "duration_ms": row.duration_ms,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]
        )
    finally:
        await db.close()


async def get_transcript(payload: TranscriptInput, _context):
    db, repo_cls = await _speech_repo(_context)
    try:
        organization_id = _context.tenant_id if _context.tenant_id != _context.user_id else None
        repo = repo_cls(db)
        transcript = await repo.get_transcript_for_user(
            payload.transcript_id,
            _context.user_id,
            organization_id=organization_id,
        )
        if transcript is None:
            raise ToolExecutionDenied("Transcript not found")
        segments = await repo.list_segments(transcript.id, limit=500)
        return TranscriptOutput(
            transcript_id=transcript.id,
            recording_id=transcript.recording_id,
            text=transcript.text[:20_000],
            language=transcript.language,
            segments=[
                {
                    "id": segment.id,
                    "start_ms": segment.start_ms,
                    "end_ms": segment.end_ms,
                    "text": segment.text,
                    "speaker_id": segment.speaker_id,
                }
                for segment in segments
            ],
        )
    finally:
        await db.close()


def register_speech_tools(registry: TypedToolRegistry) -> None:
    registry.register(
        ToolDefinition(
            identifier="speech.list_recordings",
            version=1,
            description="List authorized speech recordings.",
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=ListRecordingsInput,
        output_model=RecordingListOutput,
        handler=list_recordings,
    )
    registry.register(
        ToolDefinition(
            identifier="speech.get_transcript",
            version=1,
            description="Read an authorized timestamped transcript.",
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=TranscriptInput,
        output_model=TranscriptOutput,
        handler=get_transcript,
    )
