"""Database cleanup of content derived from a recording's transcript."""

from __future__ import annotations

import json

from sqlalchemy import delete, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.ai.models import AiWorkflowRun
from backend.modules.meetings.models import Meeting, MeetingActionProposal
from backend.modules.notes.models import VoiceNote
from backend.modules.rag.jobs import enqueue_rag_event
from backend.modules.rag.repository import RagRepository
from backend.modules.speech.models import SpeechRecording


async def purge_derived_content(
    db: AsyncSession, recording: SpeechRecording, *, retain_saved: bool
) -> set[tuple[str, str | None]]:
    """Remove transcript indexes; keep saved notes/meetings only for scheduled expiry.

    All database mutations and outbox events join the caller's transaction.
    """
    meetings = list(
        (
            await db.scalars(
                select(Meeting).where(
                    Meeting.recording_id == recording.id,
                    Meeting.user_id == recording.user_id,
                )
            )
        ).all()
    )
    rag = RagRepository(db)
    retiring_meeting_ids = [meeting.id for meeting in meetings]
    invalidations: set[tuple[str, str | None]] = set()
    for meeting in meetings:
        for index_key in ("rag_document_id", "rag_minutes_document_id"):
            document_id = (meeting.metadata_json or {}).get(index_key)
            if isinstance(document_id, str):
                document = await rag.get_document(document_id, for_update=True)
                if document is not None and document.user_id == recording.user_id:
                    metadata = json.loads(document.metadata_json or "{}")
                    owner_meeting_id = metadata.get("meeting_id")
                    owner_meeting = (
                        await db.get(Meeting, owner_meeting_id)
                        if isinstance(owner_meeting_id, str)
                        else None
                    )
                    other_meeting = await db.scalar(
                        select(Meeting.id)
                        .where(
                            Meeting.user_id == recording.user_id,
                            Meeting.deleted_at.is_(None),
                            Meeting.id.notin_(retiring_meeting_ids),
                            or_(
                                Meeting.metadata_json["rag_document_id"].as_string() == document_id,
                                Meeting.metadata_json["rag_minutes_document_id"].as_string()
                                == document_id,
                            ),
                        )
                        .limit(1)
                    )
                    if (
                        isinstance(owner_meeting_id, str)
                        and (
                            owner_meeting is None
                            or owner_meeting.id in retiring_meeting_ids
                            or owner_meeting.deleted_at is not None
                        )
                        and other_meeting is None
                    ):
                        await rag.soft_delete_document(document)
                        await rag.cancel_active_ingestion_jobs(document.id)
                        await enqueue_rag_event(
                            db,
                            operation="cleanup",
                            document_id=document.id,
                            user_id=document.user_id,
                            storage_path=document.storage_path,
                        )
                        invalidations.add((document.user_id, document.project_id))
        if retain_saved:
            meeting.metadata_json = {
                key: value
                for key, value in (meeting.metadata_json or {}).items()
                if key not in {"rag_document_id", "rag_minutes_document_id"}
            }
    if not retain_saved:
        action_workflows = (
            select(literal("meeting-action:") + MeetingActionProposal.id)
            .join(Meeting, Meeting.id == MeetingActionProposal.meeting_id)
            .where(Meeting.recording_id == recording.id, Meeting.user_id == recording.user_id)
        )
        await db.execute(
            delete(AiWorkflowRun).where(
                AiWorkflowRun.user_id == recording.user_id,
                AiWorkflowRun.idempotency_key.in_(action_workflows),
            )
        )
        await db.execute(delete(VoiceNote).where(VoiceNote.recording_id == recording.id))
        await db.execute(delete(Meeting).where(Meeting.recording_id == recording.id))
    return invalidations
