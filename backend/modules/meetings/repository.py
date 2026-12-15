"""Persistence for meetings, participants, decisions and action proposals."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from backend.core.config import settings
from backend.modules.meetings.models import (
    Meeting,
    MeetingActionProposal,
    MeetingAnalysisChunk,
    MeetingAnalysisRun,
    MeetingDecision,
    MeetingParticipant,
)
from sqlalchemy import JSON, and_, cast, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB, array
from sqlalchemy.ext.asyncio import AsyncSession

_ANALYSIS_ADMISSION_LOCK = 53497031


class MeetingsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, *, user_id: str, **values: Any) -> Meeting:
        meeting = Meeting(user_id=user_id, **values)
        self.db.add(meeting)
        await self.db.flush()
        return meeting

    async def get(
        self, meeting_id: str, user_id: str, *, organization_id: str | None = None
    ) -> Meeting | None:
        conditions = [
            Meeting.id == meeting_id,
            Meeting.user_id == user_id,
            Meeting.deleted_at.is_(None),
        ]
        conditions.append(
            Meeting.organization_id.is_(None)
            if organization_id is None
            else Meeting.organization_id == organization_id
        )
        result = await self.db.execute(select(Meeting).where(*conditions))
        return result.scalar_one_or_none()

    async def get_by_recording(self, recording_id: str, user_id: str) -> Meeting | None:
        result = await self.db.execute(
            select(Meeting).where(
                Meeting.recording_id == recording_id,
                Meeting.user_id == user_id,
                Meeting.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def get_meeting_unscoped(self, meeting_id: str) -> Meeting | None:
        result = await self.db.execute(
            select(Meeting).where(
                Meeting.id == meeting_id,
                Meeting.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def list(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int,
        status: str | None = None,
        organization_id: str | None = None,
    ) -> tuple[list[Meeting], int]:
        conditions = [Meeting.user_id == user_id, Meeting.deleted_at.is_(None)]
        conditions.append(
            Meeting.organization_id.is_(None)
            if organization_id is None
            else Meeting.organization_id == organization_id
        )
        if status:
            conditions.append(Meeting.status == status)
        total = await self.db.scalar(select(func.count()).select_from(Meeting).where(*conditions))
        result = await self.db.execute(
            select(Meeting)
            .where(*conditions)
            .order_by(Meeting.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def search(  # noqa: PLR0913
        self,
        user_id: str,
        *,
        query: str,
        limit: int,
        offset: int = 0,
        organization_id: str | None = None,
        project_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
    ) -> tuple[list[Meeting], int]:
        conditions = [Meeting.user_id == user_id, Meeting.deleted_at.is_(None)]
        conditions.append(
            Meeting.organization_id.is_(None)
            if organization_id is None
            else Meeting.organization_id == organization_id
        )
        if project_id:
            conditions.append(Meeting.project_id == project_id)
        if statuses:
            conditions.append(Meeting.status.in_(statuses))
        if query.strip():
            pattern = f"%{query.strip()}%"
            conditions.append(or_(Meeting.title.ilike(pattern), Meeting.summary.ilike(pattern)))
        total = await self.db.scalar(select(func.count()).select_from(Meeting).where(*conditions))
        result = await self.db.execute(
            select(Meeting)
            .where(*conditions)
            .order_by(Meeting.created_at.desc(), Meeting.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def add_participant(self, meeting: Meeting, **values: Any) -> MeetingParticipant:
        participant = MeetingParticipant(meeting_id=meeting.id, **values)
        self.db.add(participant)
        await self.db.flush()
        return participant

    async def list_participants(self, meeting_id: str) -> list[MeetingParticipant]:
        result = await self.db.execute(
            select(MeetingParticipant)
            .where(MeetingParticipant.meeting_id == meeting_id)
            .order_by(MeetingParticipant.speaker_label)
        )
        return list(result.scalars().all())

    async def add_decision(self, meeting: Meeting, **values: Any) -> MeetingDecision:
        decision = MeetingDecision(meeting_id=meeting.id, **values)
        self.db.add(decision)
        await self.db.flush()
        return decision

    async def list_decisions(self, meeting_id: str) -> list[MeetingDecision]:
        result = await self.db.execute(
            select(MeetingDecision)
            .where(MeetingDecision.meeting_id == meeting_id)
            .order_by(MeetingDecision.created_at)
        )
        return list(result.scalars().all())

    async def add_action(self, meeting: Meeting, **values: Any) -> MeetingActionProposal:
        action = MeetingActionProposal(meeting_id=meeting.id, **values)
        self.db.add(action)
        await self.db.flush()
        return action

    async def list_actions(self, meeting_id: str) -> list[MeetingActionProposal]:
        result = await self.db.execute(
            select(MeetingActionProposal)
            .where(MeetingActionProposal.meeting_id == meeting_id)
            .order_by(MeetingActionProposal.position)
        )
        return list(result.scalars().all())

    async def get_actions(
        self, meeting_id: str, action_ids: list[str], *, for_update: bool = False
    ) -> list[MeetingActionProposal]:
        if not action_ids:
            return []
        statement = (
            select(MeetingActionProposal)
            .where(
                MeetingActionProposal.meeting_id == meeting_id,
                MeetingActionProposal.id.in_(action_ids),
            )
            .order_by(MeetingActionProposal.id)
        )
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(statement)
        return list(result.scalars().all())

    async def get_by_recording_id(self, recording_id: str) -> Meeting | None:
        return await self.db.scalar(
            select(Meeting).where(
                Meeting.recording_id == recording_id,
                Meeting.deleted_at.is_(None),
            )
        )

    async def next_analysis_version(self, meeting_id: str) -> int:
        result = await self.db.execute(
            update(Meeting)
            .where(Meeting.id == meeting_id)
            .values(analysis_version=Meeting.analysis_version + 1)
            .returning(Meeting.analysis_version)
        )
        return int(result.scalar_one())

    async def supersede_unapproved(self, meeting_id: str, analysis_version: int) -> None:
        await self.db.execute(
            update(MeetingDecision)
            .where(
                MeetingDecision.meeting_id == meeting_id,
                MeetingDecision.status == "proposed",
                MeetingDecision.analysis_version < analysis_version,
            )
            .values(status="superseded")
        )
        await self.db.execute(
            update(MeetingActionProposal)
            .where(
                MeetingActionProposal.meeting_id == meeting_id,
                MeetingActionProposal.status == "proposed",
                MeetingActionProposal.analysis_version < analysis_version,
            )
            .values(status="superseded")
        )
        await self.db.flush()

    async def claim_action(
        self,
        meeting_id: str,
        action_id: str,
        *,
        revision: int,
        parameters_hash: str,
        approved_by: str,
        approval_cutoff,
    ) -> bool:
        result = await self.db.execute(
            update(MeetingActionProposal)
            .where(
                MeetingActionProposal.id == action_id,
                MeetingActionProposal.meeting_id == meeting_id,
                MeetingActionProposal.status == "approved",
                MeetingActionProposal.revision == revision,
                MeetingActionProposal.parameters_hash == parameters_hash,
                MeetingActionProposal.approved_by == approved_by,
                MeetingActionProposal.approved_at > approval_cutoff,
            )
            .values(status="executing")
            .returning(MeetingActionProposal.id)
        )
        return result.scalar_one_or_none() is not None

    async def finish_action(
        self, action_id: str, *, status: str, execution_ref: str | None
    ) -> None:
        await self.db.execute(
            update(MeetingActionProposal)
            .where(MeetingActionProposal.id == action_id)
            .values(status=status, execution_ref=execution_ref)
        )

    async def get_action_by_key(
        self, meeting_id: str, action_key: str
    ) -> MeetingActionProposal | None:
        result = await self.db.execute(
            select(MeetingActionProposal).where(
                MeetingActionProposal.meeting_id == meeting_id,
                MeetingActionProposal.action_key == action_key,
            )
        )
        return result.scalar_one_or_none()

    async def get_decision_by_key(
        self, meeting_id: str, decision_key: str
    ) -> MeetingDecision | None:
        result = await self.db.execute(
            select(MeetingDecision).where(
                MeetingDecision.meeting_id == meeting_id,
                MeetingDecision.decision_key == decision_key,
            )
        )
        return result.scalar_one_or_none()

    async def get_analysis_run_by_key(
        self, meeting_id: str, analysis_key: str
    ) -> MeetingAnalysisRun | None:
        result = await self.db.execute(
            select(MeetingAnalysisRun).where(
                MeetingAnalysisRun.meeting_id == meeting_id,
                MeetingAnalysisRun.analysis_key == analysis_key,
            )
        )
        return result.scalar_one_or_none()

    async def lock_meeting_for_analysis(self, meeting_id: str) -> Meeting | None:
        return await self.db.scalar(
            select(Meeting)
            .where(Meeting.id == meeting_id, Meeting.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    async def invalidate_actions_for_transcript(
        self, meeting_id: str, transcript_version: int
    ) -> None:
        """Supersede unexecuted proposals bound to an older transcript revision."""

        await self.db.execute(
            update(MeetingDecision)
            .where(
                MeetingDecision.meeting_id == meeting_id,
                MeetingDecision.status == "proposed",
                MeetingDecision.transcript_version < transcript_version,
            )
            .values(status="superseded")
        )
        await self.db.execute(
            update(MeetingActionProposal)
            .where(
                MeetingActionProposal.meeting_id == meeting_id,
                MeetingActionProposal.status.in_(("proposed", "approved")),
                MeetingActionProposal.transcript_version < transcript_version,
            )
            .values(
                status="superseded",
                approved_by=None,
                approved_at=None,
                resolution_status="needs_review",
            )
        )
        await self.db.flush()

    async def supersede_analysis_runs(self, meeting_id: str) -> None:
        await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.meeting_id == meeting_id,
                MeetingAnalysisRun.status.in_(("queued", "retry", "running")),
            )
            .values(
                status="cancelled",
                stage="cancelled",
                lease_expires_at=None,
                completed_at=datetime.now(UTC),
            )
        )

    async def create_analysis_run(self, **values: Any) -> MeetingAnalysisRun:
        run = MeetingAnalysisRun(**values)
        self.db.add(run)
        await self.db.flush()
        return run

    async def get_analysis_run(self, run_id: str) -> MeetingAnalysisRun | None:
        result = await self.db.execute(
            select(MeetingAnalysisRun).where(MeetingAnalysisRun.id == run_id)
        )
        return result.scalar_one_or_none()

    async def get_analysis_run_for_user(
        self, run_id: str, user_id: str, *, organization_id: str | None = None
    ) -> MeetingAnalysisRun | None:
        conditions = [
            MeetingAnalysisRun.id == run_id,
            Meeting.user_id == user_id,
            Meeting.deleted_at.is_(None),
        ]
        conditions.append(
            Meeting.organization_id.is_(None)
            if organization_id is None
            else Meeting.organization_id == organization_id
        )
        result = await self.db.execute(
            select(MeetingAnalysisRun)
            .join(Meeting, Meeting.id == MeetingAnalysisRun.meeting_id)
            .where(*conditions)
        )
        return result.scalar_one_or_none()

    async def get_latest_analysis_run(self, meeting_id: str) -> MeetingAnalysisRun | None:
        result = await self.db.execute(
            select(MeetingAnalysisRun)
            .where(MeetingAnalysisRun.meeting_id == meeting_id)
            .order_by(MeetingAnalysisRun.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def claim_analysis_run(
        self, run_id: str, *, lease_seconds: int
    ) -> MeetingAnalysisRun | None:
        # Serialize only the short admission transaction, never model calls.
        await self.db.execute(select(func.pg_advisory_xact_lock(_ANALYSIS_ADMISSION_LOCK)))
        target = await self.get_analysis_run(run_id)
        if target is None:
            return None
        meeting = await self.get_meeting_unscoped(target.meeting_id)
        if meeting is None:
            return None
        active = (
            select(func.count())
            .select_from(MeetingAnalysisRun)
            .join(Meeting)
            .where(
                MeetingAnalysisRun.status == "running",
                MeetingAnalysisRun.lease_expires_at > datetime.now(UTC),
            )
        )
        if (await self.db.scalar(active) or 0) >= settings.MEETING_ANALYSIS_MAX_ACTIVE_RUNS:
            return None
        tenant = (
            (Meeting.organization_id == meeting.organization_id)
            if meeting.organization_id
            else and_(Meeting.organization_id.is_(None), Meeting.user_id == meeting.user_id)
        )
        if (
            await self.db.scalar(active.where(tenant)) or 0
        ) >= settings.MEETING_ANALYSIS_MAX_ACTIVE_RUNS_PER_TENANT:
            return None
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.attempts < settings.MEETING_ANALYSIS_MAX_ATTEMPTS,
                or_(
                    MeetingAnalysisRun.status.in_(("queued", "retry")),
                    and_(
                        MeetingAnalysisRun.status == "running",
                        or_(
                            MeetingAnalysisRun.lease_expires_at.is_(None),
                            MeetingAnalysisRun.lease_expires_at < now,
                        ),
                    ),
                ),
            )
            .values(
                status="running",
                stage="claiming",
                attempts=MeetingAnalysisRun.attempts + 1,
                started_at=func.coalesce(MeetingAnalysisRun.started_at, now),
                lease_expires_at=now + timedelta(seconds=lease_seconds),
                fencing_token=MeetingAnalysisRun.fencing_token + 1,
                error_message=None,
            )
            .returning(MeetingAnalysisRun.id, MeetingAnalysisRun.fencing_token)
        )
        row = result.one_or_none()
        if row is None:
            return None
        return await self.get_analysis_run(str(row[0]))

    async def renew_analysis_lease(
        self, run_id: str, *, fencing_token: int, lease_seconds: int
    ) -> bool:
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.status == "running",
                MeetingAnalysisRun.fencing_token == fencing_token,
                MeetingAnalysisRun.lease_expires_at > datetime.now(UTC),
            )
            .values(lease_expires_at=now + timedelta(seconds=lease_seconds))
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def update_analysis_progress(  # noqa: PLR0913
        self,
        run_id: str,
        *,
        fencing_token: int,
        stage: str,
        total_chunks: int | None = None,
        completed_chunks: int | None = None,
        provider: str | None = None,
        model: str | None = None,
        processing_policy: str | None = None,
    ) -> bool:
        values: dict[str, Any] = {"stage": stage}
        if total_chunks is not None:
            values["total_chunks"] = total_chunks
        if completed_chunks is not None:
            values["completed_chunks"] = completed_chunks
        if provider is not None:
            values["provider"] = provider
        if model is not None:
            values["model"] = model
        if processing_policy is not None:
            values["processing_policy"] = processing_policy
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.status == "running",
                MeetingAnalysisRun.fencing_token == fencing_token,
                MeetingAnalysisRun.lease_expires_at > datetime.now(UTC),
            )
            .values(**values)
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def complete_analysis_run(self, run_id: str, *, fencing_token: int) -> bool:
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.status == "running",
                MeetingAnalysisRun.fencing_token == fencing_token,
                MeetingAnalysisRun.lease_expires_at > datetime.now(UTC),
            )
            .values(
                status="completed",
                stage="completed",
                lease_expires_at=None,
                completed_at=datetime.now(UTC),
            )
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def fail_analysis_run(
        self,
        run_id: str,
        *,
        fencing_token: int | None,
        error_message: str,
        retryable: bool,
    ) -> bool:
        conditions = [
            MeetingAnalysisRun.id == run_id,
            MeetingAnalysisRun.status.in_(("running", "queued", "retry")),
        ]
        if fencing_token is not None:
            conditions.extend(
                [
                    MeetingAnalysisRun.fencing_token == fencing_token,
                    MeetingAnalysisRun.status == "running",
                    MeetingAnalysisRun.lease_expires_at > datetime.now(UTC),
                ]
            )
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(*conditions)
            .values(
                status="retry" if retryable else "failed",
                stage="failed" if not retryable else "retry",
                error_message=error_message[:500],
                lease_expires_at=None,
                completed_at=None if retryable else datetime.now(UTC),
            )
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def save_analysis_checkpoint(
        self, run_id: str, *, fencing_token: int, key: str, value: dict
    ) -> bool:
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.status == "running",
                MeetingAnalysisRun.fencing_token == fencing_token,
                MeetingAnalysisRun.lease_expires_at > datetime.now(UTC),
            )
            .values(
                checkpoint_json=cast(
                    func.jsonb_set(
                        cast(MeetingAnalysisRun.checkpoint_json, JSONB),
                        array([key]),
                        literal(value, type_=JSONB),
                        True,
                    ),
                    JSON,
                )
            )
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def cancel_analysis_run(self, run_id: str) -> bool:
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.status.in_(("queued", "retry", "running")),
            )
            .values(
                status="cancelled",
                stage="cancelled",
                lease_expires_at=None,
                completed_at=datetime.now(UTC),
            )
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def save_analysis_chunk(
        self,
        *,
        run_id: str,
        chunk_index: int,
        input_digest: str,
        fencing_token: int,
        output_json: dict,
        attempts: int,
    ) -> bool:
        if not await self.update_analysis_progress(
            run_id, fencing_token=fencing_token, stage="extracting"
        ):
            return False
        existing = await self.db.scalar(
            select(MeetingAnalysisChunk).where(
                MeetingAnalysisChunk.run_id == run_id,
                MeetingAnalysisChunk.chunk_index == chunk_index,
            )
        )
        if existing is None:
            self.db.add(
                MeetingAnalysisChunk(
                    run_id=run_id,
                    chunk_index=chunk_index,
                    input_digest=input_digest,
                    status="completed",
                    attempts=attempts,
                    output_json=output_json,
                    fencing_token=fencing_token,
                    completed_at=datetime.now(UTC),
                )
            )
        else:
            existing.status = "completed"
            existing.input_digest = input_digest
            existing.attempts = attempts
            existing.output_json = output_json
            existing.fencing_token = fencing_token
            existing.error_message = None
            existing.completed_at = datetime.now(UTC)
        await self.db.flush()
        return True

    async def list_completed_analysis_chunks(self, run_id: str) -> list[MeetingAnalysisChunk]:
        result = await self.db.execute(
            select(MeetingAnalysisChunk)
            .where(
                MeetingAnalysisChunk.run_id == run_id,
                MeetingAnalysisChunk.status == "completed",
                MeetingAnalysisChunk.output_json.is_not(None),
            )
            .order_by(MeetingAnalysisChunk.chunk_index)
        )
        return list(result.scalars().all())

    async def list_recoverable_analysis_runs(self, *, limit: int = 100) -> list[MeetingAnalysisRun]:
        now = datetime.now(UTC)
        result = await self.db.execute(
            select(MeetingAnalysisRun)
            .where(
                or_(
                    MeetingAnalysisRun.status.in_(("queued", "retry")),
                    and_(
                        MeetingAnalysisRun.status == "running",
                        or_(
                            MeetingAnalysisRun.lease_expires_at.is_(None),
                            MeetingAnalysisRun.lease_expires_at < now,
                        ),
                    ),
                )
            )
            .order_by(MeetingAnalysisRun.created_at)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def reserve_analysis_recovery(self, run_id: str) -> bool:
        """Reserve one recovery window atomically; live claims remain protected."""
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.updated_at <= now - timedelta(seconds=30),
                or_(
                    MeetingAnalysisRun.status.in_(("queued", "retry")),
                    and_(
                        MeetingAnalysisRun.status == "running",
                        or_(
                            MeetingAnalysisRun.lease_expires_at.is_(None),
                            MeetingAnalysisRun.lease_expires_at <= now,
                        ),
                    ),
                ),
            )
            .values(updated_at=now)
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def fail_exhausted_analysis_run(self, run_id: str) -> bool:
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(MeetingAnalysisRun)
            .where(
                MeetingAnalysisRun.id == run_id,
                MeetingAnalysisRun.attempts >= settings.MEETING_ANALYSIS_MAX_ATTEMPTS,
                or_(
                    MeetingAnalysisRun.status.in_(("queued", "retry")),
                    and_(
                        MeetingAnalysisRun.status == "running",
                        or_(
                            MeetingAnalysisRun.lease_expires_at.is_(None),
                            MeetingAnalysisRun.lease_expires_at <= now,
                        ),
                    ),
                ),
            )
            .values(
                status="failed",
                stage="failed",
                error_message="Meeting analysis retry budget exhausted",
                completed_at=now,
                lease_expires_at=None,
            )
            .returning(MeetingAnalysisRun.id)
        )
        return result.scalar_one_or_none() is not None

    async def count_completed_analysis_chunks(self, run_id: str) -> int:
        result = await self.db.scalar(
            select(func.count())
            .select_from(MeetingAnalysisChunk)
            .where(
                MeetingAnalysisChunk.run_id == run_id,
                MeetingAnalysisChunk.status == "completed",
            )
        )
        return int(result or 0)
