"""Module-owned speech-reading tools for the shared tool registry."""

from __future__ import annotations

from pydantic import BaseModel, Field

from backend.core.config import settings
from backend.core.processing_policy import (
    PolicyViolation,
    current_policy,
    ensure_text_allowed,
    recording_policy,
    strictest,
)
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
)


class ListRecordingsInput(BaseModel):
    limit: int = Field(default=20, ge=1, le=50)
    organization_id: str | None = Field(default=None, min_length=1, max_length=128)


class TranscriptInput(BaseModel):
    transcript_id: str = Field(min_length=1, max_length=64)
    organization_id: str | None = Field(default=None, min_length=1, max_length=128)


class RecordingListOutput(BaseModel):
    recordings: list[dict]


class TranscriptOutput(BaseModel):
    transcript_id: str
    recording_id: str
    text: str
    language: str | None = None
    segments: list[dict] = Field(default_factory=list)


def _bounded_segments(segments) -> list[dict]:
    remaining = 20_000
    result = []
    for segment in segments:
        text = segment.text[: min(2000, remaining)]
        if not text:
            break
        result.append(
            {
                "id": segment.id,
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "text": text,
                "speaker_id": segment.speaker_id,
            }
        )
        remaining -= len(text)
        if remaining == 0:
            break
    return result


async def _speech_repo(_context: ToolExecutionContext):
    from backend.core.db.session import SessionLocal  # noqa: PLC0415
    from backend.modules.speech.repository import SpeechRepository  # noqa: PLC0415

    if not settings.STT_ENABLED:
        raise ToolExecutionDenied("Speech is disabled")
    return SessionLocal(), SpeechRepository


def _selected_organization(context, requested: str | None) -> str | None:
    if requested is not None and requested != context.organization_id:
        raise ToolExecutionDenied("Requested organization is outside the run scope")
    return context.organization_id


async def _authorize_organization(db, user_id: str, organization_id: str | None) -> None:
    if organization_id is None:
        return
    from backend.modules.identity.organizations.repository import OrganizationsRepository  # noqa: PLC0415

    if await OrganizationsRepository(db).get_membership(organization_id, user_id) is None:
        raise ToolExecutionDenied("Organization access denied")


async def list_recordings(payload: ListRecordingsInput, _context):
    db, repo_cls = await _speech_repo(_context)
    try:
        organization_id = _selected_organization(_context, payload.organization_id)
        await _authorize_organization(db, _context.user_id, organization_id)
        rows, _total = await repo_cls(db).list_recordings(
            _context.user_id,
            limit=payload.limit,
            offset=0,
            organization_id=organization_id,
        )
        if _context.provider_key is None:
            raise ToolExecutionDenied("Recording processing provider is required")
        from backend.modules.identity.organizations.policy import resolve_for_organization  # noqa: PLC0415

        organization_policy = await resolve_for_organization(db, organization_id)
        permitted = []
        for row in rows:
            try:
                ensure_text_allowed(
                    strictest(current_policy(), recording_policy(row), organization_policy),
                    provider_key=_context.provider_key,
                )
            except PolicyViolation:
                continue
            permitted.append(row)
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
                for row in permitted
            ]
        )
    finally:
        await db.close()


async def get_transcript(payload: TranscriptInput, _context):
    db, repo_cls = await _speech_repo(_context)
    try:
        organization_id = _selected_organization(_context, payload.organization_id)
        await _authorize_organization(db, _context.user_id, organization_id)
        repo = repo_cls(db)
        transcript = await repo.get_transcript_for_user(
            payload.transcript_id,
            _context.user_id,
            organization_id=organization_id,
        )
        if transcript is None:
            raise ToolExecutionDenied("Transcript not found")
        recording = await repo.get_recording(
            transcript.recording_id, _context.user_id, organization_id=organization_id
        )
        if recording is None:
            raise ToolExecutionDenied("Recording not found")
        from backend.modules.identity.organizations.policy import resolve_for_organization  # noqa: PLC0415

        policy = strictest(
            current_policy(),
            recording_policy(recording),
            await resolve_for_organization(db, organization_id),
        )
        if _context.provider_key is None:
            raise ToolExecutionDenied("Transcript processing provider is required")
        ensure_text_allowed(policy, provider_key=_context.provider_key)
        segments = await repo.list_segments(transcript.id, limit=500)
        return TranscriptOutput(
            transcript_id=transcript.id,
            recording_id=transcript.recording_id,
            text=transcript.text[:20_000],
            language=transcript.language,
            segments=_bounded_segments(segments),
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
