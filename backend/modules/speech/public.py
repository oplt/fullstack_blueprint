"""Scoped speech reads and recording controls for notes, meetings and AI."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.processing_policy import ProcessingPolicy, recording_policy
from backend.modules.speech.repository import SpeechRepository

__all__ = ["RecordingSummary", "SpeechAccess", "TranscriptSummary"]


@dataclass(frozen=True, slots=True)
class RecordingSummary:
    id: str
    conversation_id: str | None
    project_id: str | None
    organization_id: str | None
    mode: str
    status: str
    processing_policy: ProcessingPolicy


@dataclass(frozen=True, slots=True)
class TranscriptSummary:
    id: str
    recording_id: str
    text: str


class SpeechAccess:
    def __init__(self, db: AsyncSession):
        self._repo = SpeechRepository(db)

    async def get_recording(
        self, recording_id: str, user_id: str, *, organization_id: str | None
    ) -> RecordingSummary | None:
        row = await self._repo.get_recording(recording_id, user_id, organization_id=organization_id)
        if row is None:
            return None
        return RecordingSummary(
            row.id,
            row.conversation_id,
            row.project_id,
            row.organization_id,
            row.mode,
            row.status,
            recording_policy(row),
        )

    async def get_transcript_for_user(
        self, transcript_id: str, user_id: str, *, organization_id: str | None
    ) -> TranscriptSummary | None:
        row = await self._repo.get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
        return TranscriptSummary(row.id, row.recording_id, row.text) if row is not None else None

    async def has_original_audio(self, recording_id: str) -> bool:
        return bool(await self._repo.list_assets(recording_id, original_only=True))

    async def cancel_capture(self, recording_id: str, user_id: str) -> bool:
        return await self._repo.transition_recording(
            recording_id,
            user_id=user_id,
            from_statuses=("initialized", "recording"),
            to_status="cancelled",
        )
