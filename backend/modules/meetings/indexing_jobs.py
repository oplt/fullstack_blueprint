"""Recoverable minutes indexing after successful analysis publication."""

from __future__ import annotations

from backend.core.processing_policy import use_policy
from backend.modules.events.domain import DomainEvent
from backend.modules.events.public import record_event
from backend.modules.meetings.analysis_contracts import MeetingAnalysis
from backend.modules.meetings.job_context import current_meeting_policy


async def enqueue_minutes_indexing(db, run_id: str) -> None:
    await record_event(
        db,
        DomainEvent(
            event_type="meetings.analysis.published.v1",
            aggregate_type="meeting_analysis_run",
            aggregate_id=run_id,
            producer="meetings",
            dedupe_key=f"meeting-analysis-published:{run_id}",
            payload={"analysis_run_id": run_id},
        ),
    )


async def enqueue_transcript_indexing(
    db, *, meeting_id: str, transcript_id: str, version: int
) -> None:
    await record_event(
        db,
        DomainEvent(
            event_type="meetings.transcript.index.v1",
            aggregate_type="meeting",
            aggregate_id=meeting_id,
            producer="meetings",
            dedupe_key=f"meeting-transcript-index:{transcript_id}:{version}",
            payload={"meeting_id": meeting_id, "transcript_id": transcript_id, "version": version},
        ),
    )


async def index_finalized_transcript(event) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker boundary
    from backend.modules.meetings.service import MeetingsService  # noqa: PLC0415

    async with SessionLocal() as db:
        service = MeetingsService(db)
        meeting = await service.repo.get_meeting_unscoped(str(event.payload["meeting_id"]))
        if meeting is None or meeting.deleted_at is not None:
            return
        transcript = await service.transcript(meeting.id, meeting.user_id, meeting.organization_id)
        if (
            transcript["transcript_id"] != event.payload["transcript_id"]
            or transcript["transcript_version"] != event.payload["version"]
        ):
            return
        policy = await current_meeting_policy(service, meeting)
        with use_policy(policy):
            await service.index_transcript(
                meeting, transcript, transcript["segments"], propagate=True
            )
        await db.commit()


async def index_published_meeting(event) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker boundary
    from backend.modules.meetings.service import MeetingsService  # noqa: PLC0415

    async with SessionLocal() as db:
        service = MeetingsService(db)
        run = await service.repo.get_analysis_run(str(event.payload["analysis_run_id"]))
        if run is None or run.status != "completed":
            return
        meeting = await service.repo.get_meeting_unscoped(run.meeting_id)
        if meeting is None:
            return
        latest = await service.repo.get_latest_analysis_run(meeting.id)
        if latest is None or latest.id != run.id:
            return
        transcript = await service.transcript(meeting.id, meeting.user_id, meeting.organization_id)
        if transcript["transcript_digest"] != run.transcript_digest:
            return
        policy = await current_meeting_policy(service, meeting)
        analysis = MeetingAnalysis.model_validate(run.checkpoint_json["published_analysis"])
        with use_policy(policy):
            await service.index_minutes(
                meeting,
                analysis,
                transcript_version=run.transcript_version,
                analysis_run_id=run.id,
                propagate=True,
            )
