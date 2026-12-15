"""Meeting intelligence: analysis, evidence-backed decisions and actions.

Analysis is deterministic by default so it works without an LLM. Proposals are
never executed until explicitly approved, and execution records an idempotency
reference so retries cannot create duplicate tasks or projects.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from backend.core.config import settings
from backend.core.processing_policy import (
    allows_cloud_embeddings,
    provider_is_remote,
    strictest,
    use_policy,
)
from backend.modules.agents.contracts import (
    ToolExecutionContext,
    immutable_action_hash,
)
from backend.modules.agents.execution_ledger import PostgresExecutionLedger
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.models import AiToolApproval, AiWorkflowRun
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.identity.public import Principal, get_user, organization_role
from backend.modules.meetings.action_execution import (
    action_parameters,
    build_execution_key,
    build_request_key,
    execution_reference,
    parameters_hash,
    tool_identifier_for,
    verify_action_evidence,
)
from backend.modules.meetings.action_resolution import (
    meeting_local_date,
    resolve_assignee,
    resolve_deadline,
)
from backend.modules.meetings.analysis import (
    MeetingAnalysisService,
    MeetingAnalysisUnavailable,
)
from backend.modules.meetings.analysis_prompts import MEETING_ANALYSIS_PROMPT_VERSION
from backend.modules.meetings.evidence import validate_evidence
from backend.modules.meetings.models import Meeting, MeetingActionProposal, MeetingAnalysisRun
from backend.modules.meetings.repository import MeetingsRepository
from backend.modules.meetings.schemas import (
    ActionProposalResponse,
    AnalyzeResponse,
    AskMeetingResponse,
    DecisionResponse,
    ExecuteActionsResponse,
    MeetingActionOutcome,
    MeetingCreate,
    MeetingDetail,
    MeetingProcessingStatus,
    MeetingResponse,
    ParticipantCreate,
    ParticipantResponse,
)
from backend.modules.projects.errors import ProjectError
from backend.modules.projects.public import has_project_membership
from backend.modules.projects.service import ProjectsService
from backend.modules.rag.domain import RetrievalRequest
from backend.modules.rag.service import RagDocumentService, RagPipelineService
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.public import (
    RecordingSummary,
    SpeechAccess,
    SpeechJobSummary,
)
from backend.modules.speech.schemas import RecordingCreate
from backend.modules.speech.service import SpeechService
from pydantic import TypeAdapter
from sqlalchemy import delete as sqlalchemy_delete
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_MIN_QUERY_TERM_CHARS = 3
_MIN_EVIDENCE_PARTS = 2
_UNPROCESSABLE_STATUS = 422
_RETRYABLE_SPEECH_ERRORS = frozenset(
    {"timeout", "unavailable", "rate_limit", "provider", "provider_failed", "dispatch_unavailable"}
)


def _normalize_title(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", value.casefold())).strip()


class MeetingsService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = MeetingsRepository(db)
        self.speech = SpeechAccess(db)

    async def create(
        self, *, user_id: str, organization_id: str | None, payload: MeetingCreate
    ) -> MeetingResponse:
        if payload.recording_id:
            recording = await self.speech.get_recording(
                payload.recording_id, user_id, organization_id=organization_id
            )
            if recording is None:
                raise SpeechError(404, "Recording not found")
            if (
                organization_id
                and recording.organization_id
                and recording.organization_id != organization_id
            ):
                raise SpeechError(403, "Recording belongs to another organization")
            if recording.mode != "meeting":
                raise SpeechError(409, "Only meeting-mode recordings can be attached")
            if await self.repo.get_by_recording_id(payload.recording_id) is not None:
                raise SpeechError(409, "Recording is already attached to a meeting")
        if payload.project_id:
            try:
                await ProjectsService(self.db).get_project(user_id, payload.project_id)
            except ProjectError as exc:
                raise SpeechError(404, "Project not found") from exc
        meeting = await self.repo.create(
            user_id=user_id,
            organization_id=organization_id,
            project_id=payload.project_id,
            recording_id=payload.recording_id,
            title=payload.title,
            language=payload.language,
            timezone=payload.timezone,
            metadata_json=payload.metadata,
        )
        await self.db.commit()
        return MeetingResponse.model_validate(meeting)

    async def get(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> MeetingDetail:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        recording = await self._refresh_processing_state(meeting, user_id)
        job = (
            await self.speech.latest_transcription_job(meeting.recording_id)
            if meeting.recording_id and recording
            else None
        )
        run = await self.repo.get_latest_analysis_run(meeting.id)
        return MeetingDetail(
            **MeetingResponse.model_validate(meeting).model_dump(),
            processing=self._processing_status(meeting, recording, job, run),
            topics=list(((meeting.metadata_json or {}).get("analysis") or {}).get("topics") or []),
            open_questions=list(
                ((meeting.metadata_json or {}).get("analysis") or {}).get("open_questions") or []
            ),
            risks=list(((meeting.metadata_json or {}).get("analysis") or {}).get("risks") or []),
            unresolved_commitments=list(
                (meeting.metadata_json or {}).get("unresolved_commitments") or []
            ),
            participants=[
                ParticipantResponse.model_validate(p)
                for p in await self.repo.list_participants(meeting.id)
            ],
            decisions=[
                DecisionResponse.model_validate(d)
                for d in await self.repo.list_decisions(meeting.id)
            ],
            actions=[
                ActionProposalResponse.model_validate(a)
                for a in await self.repo.list_actions(meeting.id)
            ],
        )

    async def list(
        self,
        user_id: str,
        *,
        limit: int,
        offset: int,
        status: str | None = None,
        organization_id: str | None = None,
    ) -> tuple[list[MeetingResponse], int]:
        meetings, total = await self.repo.list(
            user_id,
            limit=limit,
            offset=offset,
            status=status,
            organization_id=organization_id,
        )
        return [MeetingResponse.model_validate(m) for m in meetings], total

    async def search(
        self,
        user_id: str,
        *,
        query: str,
        limit: int,
        offset: int = 0,
        organization_id: str | None = None,
        project_id: str | None = None,
        statuses: tuple[str, ...] | None = None,
    ) -> tuple[list[MeetingResponse], int]:
        meetings, total = await self.repo.search(
            user_id,
            query=query,
            limit=limit,
            offset=offset,
            organization_id=organization_id,
            project_id=project_id,
            statuses=statuses,
        )
        return [MeetingResponse.model_validate(meeting) for meeting in meetings], total

    async def start(
        self,
        meeting_id: str,
        user_id: str,
        organization_id: str | None = None,
        *,
        consent_acknowledged: bool = False,
    ) -> MeetingResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if not consent_acknowledged:
            raise SpeechError(422, "Recording consent must be acknowledged")
        if meeting.status == "recording":
            return MeetingResponse.model_validate(meeting)
        if meeting.status not in {"scheduled", "failed"}:
            raise SpeechError(409, "Meeting cannot be started from its current state")
        speech = SpeechService(self.db)
        await speech.ensure_recording_storage()
        # Storage probing is remote I/O. Re-read and lock only after it succeeds,
        # then revalidate the state before creating the recording.
        meeting = await self.db.scalar(
            select(Meeting)
            .where(Meeting.id == meeting_id, Meeting.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if meeting is None:
            raise SpeechError(404, "Meeting not found")
        if meeting.status == "recording":
            return MeetingResponse.model_validate(meeting)
        if meeting.status not in {"scheduled", "failed"}:
            raise SpeechError(409, "Meeting cannot be started from its current state")
        meeting.metadata_json = {
            **(meeting.metadata_json or {}),
            "recording_consent": {
                "acknowledged": True,
                "acknowledged_at": datetime.now(UTC).isoformat(),
                "acknowledged_by": user_id,
            },
        }
        if not meeting.recording_id:
            recording = await speech.create_recording(
                user_id=user_id,
                organization_id=meeting.organization_id,
                payload=RecordingCreate(
                    mode="meeting",
                    source="meeting",
                    title=meeting.title,
                    project_id=meeting.project_id,
                    retention="standard",
                ),
            )
            meeting.recording_id = recording.id
        if meeting.status != "recording":
            meeting.status = "recording"
            meeting.started_at = datetime.now(UTC)
        await self.db.commit()
        return MeetingResponse.model_validate(meeting)

    async def abort(
        self,
        meeting_id: str,
        user_id: str,
        organization_id: str | None = None,
        *,
        delete_audio: bool = False,
    ) -> MeetingResponse:
        """Abort a capture that never produced a finalized recording.

        A non-empty capture requires explicit audio deletion; otherwise the
        caller must stop normally so the audio is preserved and finalized.
        """

        meeting = await self._owned(meeting_id, user_id, organization_id)
        meeting = await self.db.scalar(
            select(Meeting)
            .where(Meeting.id == meeting.id, Meeting.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if meeting is None:
            raise SpeechError(404, "Meeting not found")
        if meeting.status in {"processing", "ready", "completed"}:
            raise SpeechError(409, "Meeting has already been finalized")
        if meeting.status == "cancelled":
            return MeetingResponse.model_validate(meeting)
        assets = (
            await self.speech.has_original_audio(meeting.recording_id)
            if meeting.recording_id
            else False
        )
        if assets and not delete_audio:
            raise SpeechError(
                409,
                "Recording contains audio; stop to finalize or confirm audio deletion",
            )
        meeting.status = "cancelled"
        meeting.ended_at = datetime.now(UTC)
        if meeting.recording_id and delete_audio:
            recording_id = meeting.recording_id
            meeting.recording_id = None
            await self.db.flush()
            await SpeechService(self.db).delete_recording(
                recording_id, user_id, meeting.organization_id
            )
        elif meeting.recording_id:
            await self.speech.cancel_capture(meeting.recording_id, user_id)
        await self.db.commit()
        return MeetingResponse.model_validate(meeting)

    async def delete(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> None:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if meeting.status == "recording":
            raise SpeechError(
                409, "Stop or cancel the active recording before deleting the meeting"
            )
        if meeting.recording_id:
            await SpeechService(self.db).delete_recording(
                meeting.recording_id, user_id, organization_id
            )
            return
        await self.db.execute(sqlalchemy_delete(Meeting).where(Meeting.id == meeting.id))
        await self.db.commit()

    async def stop(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> MeetingResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        meeting = await self.db.scalar(
            select(Meeting)
            .where(Meeting.id == meeting.id, Meeting.deleted_at.is_(None))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if meeting is None:
            raise SpeechError(404, "Meeting not found")
        if meeting.status != "recording" and meeting.ended_at is not None:
            return MeetingResponse.model_validate(meeting)
        if meeting.status != "recording":
            raise SpeechError(409, "Meeting is not recording")
        if not meeting.recording_id:
            raise SpeechError(409, "Meeting has no recording to finalize")
        try:
            prepared = await self.speech.prepare_finalization(
                meeting.recording_id, user_id, organization_id=meeting.organization_id
            )
        except SpeechError as exc:
            await self.db.rollback()
            if exc.status_code == _UNPROCESSABLE_STATUS:
                failed = await self._owned(meeting_id, user_id, organization_id)
                failed = await self.db.scalar(
                    select(Meeting)
                    .where(Meeting.id == failed.id, Meeting.deleted_at.is_(None))
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if failed is not None and failed.status == "recording":
                    failed.status = "failed"
                    failed.ended_at = datetime.now(UTC)
                    await self.db.commit()
            raise
        except Exception:
            await self.db.rollback()
            raise
        meeting.ended_at = datetime.now(UTC)
        meeting.status = "processing"
        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        await self.speech.dispatch_finalization(prepared, user_id=user_id)
        await self.db.refresh(meeting)
        return MeetingResponse.model_validate(meeting)

    async def add_participant(
        self,
        meeting_id: str,
        user_id: str,
        payload: ParticipantCreate,
        organization_id: str | None = None,
    ) -> ParticipantResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if payload.identity_verified and not payload.user_id:
            raise SpeechError(422, "A verified participant requires an authorized user")
        if payload.user_id:
            participant_user = await get_user(self.db, payload.user_id)
            if participant_user is None:
                raise SpeechError(404, "Participant user not found")
            if meeting.organization_id and not await organization_role(
                self.db, meeting.organization_id, payload.user_id
            ):
                raise SpeechError(403, "Participant is outside the meeting organization")
            if meeting.project_id:
                is_member = await has_project_membership(
                    self.db, meeting.project_id, payload.user_id
                )
                if not is_member:
                    raise SpeechError(403, "Participant is outside the meeting project")
            if (
                not meeting.organization_id
                and not meeting.project_id
                and payload.user_id != user_id
            ):
                raise SpeechError(
                    403,
                    "Participant mapping requires meeting project or organization",
                )
        participant = await self.repo.add_participant(
            meeting,
            display_name=payload.display_name,
            speaker_label=payload.speaker_label,
            user_id=payload.user_id,
            role=payload.role,
            identity_verified=bool(payload.user_id and payload.identity_verified),
            mapping_source="manual" if payload.user_id else None,
        )
        await self.db.commit()
        return ParticipantResponse.model_validate(participant)

    async def transcript(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> dict:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if not meeting.recording_id:
            raise SpeechError(422, "Meeting has no recording")
        detail = await SpeechService(self.db).get_recording(
            meeting.recording_id,
            user_id,
            meeting.organization_id,
            transcript_limit=None,
        )
        if (
            meeting.organization_id
            and detail.organization_id
            and detail.organization_id != meeting.organization_id
        ):
            raise SpeechError(403, "Recording belongs to another organization")
        if not detail.transcripts:
            raise SpeechError(422, "Transcript is not ready")
        canonical_candidates = [
            item
            for item in detail.transcripts
            if item.kind in {"original", "revised"} and (item.segments or item.text)
        ]
        if not canonical_candidates:
            raise SpeechError(422, "Transcript is not ready")
        canonical = max(canonical_candidates, key=lambda item: item.version)
        originals = [item for item in detail.transcripts if item.kind == "original"]
        original = min(originals, key=lambda item: item.version) if originals else None
        edits = [item for item in detail.transcripts if item.kind == "user_edit"]
        edited = max(edits, key=lambda item: item.version) if edits else None
        segments = [
            {
                "id": segment.id,
                "start_ms": segment.start_ms,
                "end_ms": segment.end_ms,
                "text": segment.text,
                "speaker": segment.speaker_id,
                "speaker_id": segment.speaker_id,
            }
            for segment in canonical.segments
        ]
        digest = hashlib.sha256(
            json.dumps(
                {
                    "transcript_id": canonical.id,
                    "version": canonical.version,
                    "segments": segments,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        return {
            "meeting_id": meeting.id,
            "recording_id": meeting.recording_id,
            "transcript_id": canonical.id,
            "transcript_version": canonical.version,
            "transcript_digest": digest,
            "edited_transcript_id": edited.id if edited else None,
            "text": canonical.text,
            "canonical_text": canonical.text,
            "raw_text": original.text if original else None,
            "raw_version": original.version if original else None,
            "corrected": canonical.created_by_user_id is not None,
            "note_text": edited.text if edited else None,
            "language": canonical.language,
            "segments": segments,
        }

    async def revise_transcript(
        self,
        meeting_id: str,
        user_id: str,
        organization_id: str | None,
        payload,
    ) -> dict:
        """Publish an immutable canonical correction and invalidate stale work."""

        meeting = await self._owned(meeting_id, user_id, organization_id)
        transcript = await self.transcript(meeting.id, user_id, organization_id)
        if payload.expected_transcript_version != transcript["transcript_version"]:
            raise SpeechError(409, "Transcript changed since review; reload before correcting")
        segments = [
            item.model_dump(mode="json") if hasattr(item, "model_dump") else dict(item)
            for item in payload.segments
        ]
        updated = await SpeechService(self.db).update_transcript(
            transcript["transcript_id"],
            user_id,
            text=payload.text,
            language=None,
            segments=segments or None,
            organization_id=organization_id,
        )
        await self.repo.supersede_analysis_runs(meeting.id)
        await self.repo.invalidate_actions_for_transcript(meeting.id, updated.version)
        meeting.metadata_json = {
            **(meeting.metadata_json or {}),
            "canonical_transcript_id": updated.id,
            "canonical_transcript_version": updated.version,
        }
        rag_metadata = meeting.metadata_json
        for key in ("rag_document_id", "rag_minutes_document_id"):
            document_id = rag_metadata.get(key)
            if isinstance(document_id, str) and document_id:
                try:
                    await RagDocumentService(self.db).ingestion.delete_document(
                        document_id=document_id,
                        user_id=user_id,
                    )
                except Exception as exc:
                    if await self._document_is_live(document_id, user_id):
                        raise SpeechError(
                            503,
                            "Previous meeting index could not be invalidated",
                        ) from exc
                rag_metadata.pop(key, None)
        rag_metadata.pop("rag_transcript_version", None)
        rag_metadata.pop("rag_minutes_transcript_version", None)
        rag_metadata.pop("rag_minutes_analysis_run_id", None)
        meeting.metadata_json = rag_metadata
        await self.db.commit()
        try:
            await self.create_analysis_run(meeting.id, user_id, organization_id, force=True)
        except Exception:
            logger.error(
                "Meeting analysis could not be queued after transcript revision meeting=%s",
                meeting.id,
            )
        return {
            "transcript_id": updated.id,
            "transcript_version": updated.version,
            "segments": [segment.model_dump(mode="json") for segment in updated.segments],
        }

    async def analyze(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> AnalyzeResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        transcript = await self.transcript(meeting_id, user_id, organization_id)
        segments = transcript["segments"]
        await self.index_transcript(meeting, transcript, segments)
        policy = await resolve_for_organization(self.db, meeting.organization_id)
        if meeting.recording_id:
            recording = await self.speech.get_recording(
                meeting.recording_id, user_id, organization_id=meeting.organization_id
            )
            if recording is not None:
                policy = strictest(policy, recording.processing_policy)
        service = MeetingAnalysisService(
            gateway=AiModelGateway(),
            policy=policy,
        )
        try:
            meeting_date = meeting_local_date(
                meeting.started_at or meeting.created_at, meeting.timezone
            )
            analysis = await service.analyze(segments, meeting_date=meeting_date)
        except MeetingAnalysisUnavailable as exc:
            logger.warning(
                "Meeting analysis unavailable meeting=%s error_type=%s",
                meeting.id,
                type(exc).__name__,
            )
            return await self._mark_analysis_unavailable(meeting, str(exc), policy)
        except Exception:
            logger.error("Meeting analysis failed meeting=%s", meeting.id)
            return await self._mark_analysis_unavailable(meeting, "Meeting analysis failed", policy)
        if not analysis.decisions and not analysis.commitments and not analysis.summary:
            return await self._mark_analysis_unavailable(
                meeting, "The analysis returned no usable content", policy
            )

        version = await self.repo.next_analysis_version(meeting.id)
        await self.repo.supersede_unapproved(meeting.id, version)
        participants = await self.repo.list_participants(meeting.id)
        allowed_user_ids = await self._allowed_participant_ids(meeting, participants)
        decisions = await self._persist_analysis_decisions(
            meeting, analysis, segments, version, transcript.get("transcript_version", 0)
        )
        actions, unresolved = await self._persist_analysis_actions(
            meeting,
            analysis,
            segments,
            version,
            transcript_version=transcript["transcript_version"],
            participants=participants,
            allowed_user_ids=allowed_user_ids,
            meeting_date=meeting_date,
        )
        await self._finalize_analysis_metadata(
            meeting, analysis, version, unresolved, commits=False
        )
        await self.db.commit()
        await self.index_minutes(
            meeting, analysis, transcript_version=transcript.get("transcript_version", 0)
        )
        await self.queue_meeting_memory(meeting, decisions, actions)
        return AnalyzeResponse(
            meeting_id=meeting.id,
            summary=analysis.summary or "",
            decisions=[DecisionResponse.model_validate(d) for d in decisions],
            actions=[ActionProposalResponse.model_validate(a) for a in actions],
            open_questions=analysis.open_questions,
            risks=analysis.risks,
        )

    async def _finalize_analysis_metadata(
        self,
        meeting: Meeting,
        analysis,
        version: int,
        unresolved: list[dict],
        *,
        commits: bool,
    ) -> None:
        meeting.summary = analysis.summary or None
        meeting.status = "completed"
        meeting.metadata_json = {
            **(meeting.metadata_json or {}),
            "analysis_source": "llm",
            "analysis_status": "completed",
            "analysis_version": version,
            "analysis": {
                "topics": analysis.topics,
                "decision_candidates": [
                    item.model_dump(mode="json") for item in analysis.decisions
                ],
                "commitment_candidates": [
                    item.model_dump(mode="json") for item in analysis.commitments
                ],
                "open_questions": analysis.open_questions,
                "risks": analysis.risks,
                "unresolved_commitments": unresolved,
            },
        }
        if commits:
            await self.db.commit()

    async def create_analysis_run(
        self,
        meeting_id: str,
        user_id: str,
        organization_id: str | None = None,
        *,
        force: bool = False,
    ) -> MeetingAnalysisRun:
        if not settings.MEETING_ANALYSIS_ENABLED:
            raise SpeechError(409, "Meeting analysis is disabled")
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if not await self.repo.lock_meeting_for_analysis(meeting.id):
            raise SpeechError(404, "Meeting not found")
        transcript = await self.transcript(meeting_id, user_id, organization_id)
        analysis_key = hashlib.sha256(
            json.dumps(
                {
                    "transcript_id": transcript["transcript_id"],
                    "transcript_version": transcript["transcript_version"],
                    "transcript_digest": transcript["transcript_digest"],
                    "prompt_version": MEETING_ANALYSIS_PROMPT_VERSION,
                    "chunk_tokens": settings.MEETING_ANALYSIS_CHUNK_TOKENS,
                    "overlap": settings.MEETING_ANALYSIS_OVERLAP_SEGMENTS,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        base_analysis_key = analysis_key
        if force:
            await self.repo.supersede_analysis_runs(meeting.id)
            analysis_key = f"{base_analysis_key}:{uuid4().hex[:8]}"
        existing = await self.repo.get_analysis_run_by_key(meeting.id, analysis_key)
        if existing is not None and existing.status in {
            "queued",
            "retry",
            "running",
            "completed",
        }:
            await self.db.commit()
            if existing.status in {"queued", "retry"}:
                await self._enqueue_analysis_run(existing.id)
            return existing
        total_chunks = 0  # The worker selects the model and plans actual bounded chunks.
        meeting_id_value = meeting.id
        try:
            run = await self.repo.create_analysis_run(
                meeting_id=meeting.id,
                organization_id=meeting.organization_id,
                transcript_id=transcript["transcript_id"],
                transcript_version=transcript["transcript_version"],
                transcript_digest=transcript["transcript_digest"],
                analysis_key=analysis_key,
                status="queued",
                stage="queued",
                completed_chunks=0,
                total_chunks=total_chunks,
                prompt_version=MEETING_ANALYSIS_PROMPT_VERSION,
                attempts=0,
                fencing_token=0,
            )
        except IntegrityError:
            await self.db.rollback()
            existing = await self.repo.get_analysis_run_by_key(meeting_id_value, analysis_key)
            if existing is None:
                raise
            return existing
        meeting.status = "processing"
        await self.db.commit()
        await self._enqueue_analysis_run(run.id)
        return run

    async def _enqueue_analysis_run(self, run_id: str) -> None:
        from backend.modules.meetings.jobs import queue_meeting_analysis  # noqa: PLC0415

        try:
            await queue_meeting_analysis(run_id)
        except Exception:
            logger.error("Meeting analysis dispatch failed; recovery will retry run=%s", run_id)

    async def queue_meeting_memory(self, meeting: Meeting, decisions, actions=()) -> None:
        """Queue only explicit, owner-attributable project meeting items.

        The transcript itself is never sent to extraction. Each job is addressed
        by stable meeting/decision/action identity, and the worker rechecks the
        current transcript version and project membership before writing.
        """
        if not meeting.project_id:
            return
        consent = (meeting.metadata_json or {}).get("recording_consent") or {}
        if not consent.get("acknowledged"):
            return
        from backend.modules.memory.config import MemoryConfig  # noqa: PLC0415
        from backend.modules.memory.jobs import queue_turn_memory_extraction  # noqa: PLC0415
        from backend.modules.memory.sources import (  # noqa: PLC0415
            build_meeting_memory_content,
            content_revision,
        )

        config = MemoryConfig.from_settings()
        if not (config.enabled and config.write_enabled and config.mem0_configured):
            return
        try:
            transcript = await self.transcript(meeting.id, meeting.user_id, meeting.organization_id)
            version = int(transcript.get("transcript_version") or 0)
        except Exception:
            logger.error("Meeting memory source unavailable meeting=%s", meeting.id)
            return
        queued: list[tuple[str, str]] = []
        for decision in decisions:
            if decision.status != "confirmed" or decision.transcript_version != version:
                continue
            content = build_meeting_memory_content(
                meeting_id=meeting.id,
                transcript_version=version,
                decision=decision,
            )
            queued.append((decision.id, content))
        for action in actions:
            if (
                action.status != "approved"
                or action.approved_by != meeting.user_id
                or action.assignee_id != meeting.user_id
                or action.transcript_version != version
            ):
                continue
            content = build_meeting_memory_content(
                meeting_id=meeting.id,
                transcript_version=version,
                action=action,
            )
            queued.append((action.id, content))
        for item_id, content in queued:
            try:
                await queue_turn_memory_extraction(
                    user_id=meeting.user_id,
                    agent_id="meeting",
                    run_id=None,
                    project_id=meeting.project_id,
                    source_message_id=meeting.id,
                    source_kind="meeting",
                    source_item_id=item_id,
                    source_revision=content_revision(content),
                )
            except Exception:
                logger.error(
                    "Meeting memory extraction queue degraded meeting=%s item=%s",
                    meeting.id,
                    item_id,
                )

    async def get_analysis_run(
        self,
        meeting_id: str,
        run_id: str,
        user_id: str,
        organization_id: str | None = None,
    ) -> MeetingAnalysisRun:
        run = await self.repo.get_analysis_run_for_user(
            run_id, user_id, organization_id=organization_id
        )
        if run is None or run.meeting_id != meeting_id:
            raise SpeechError(404, "Meeting analysis run not found")
        return run

    async def latest_analysis_run(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> MeetingAnalysisRun | None:
        await self._owned(meeting_id, user_id, organization_id)
        return await self.repo.get_latest_analysis_run(meeting_id)

    async def cancel_analysis_run(
        self,
        meeting_id: str,
        run_id: str,
        user_id: str,
        organization_id: str | None = None,
    ) -> MeetingAnalysisRun:
        await self._owned(meeting_id, user_id, organization_id)
        run = await self.repo.get_analysis_run(run_id)
        if run is None or run.meeting_id != meeting_id:
            raise SpeechError(404, "Meeting analysis run not found")
        if not await self.repo.cancel_analysis_run(run.id):
            raise SpeechError(409, "Meeting analysis run cannot be cancelled")
        meeting = await self.repo.get_meeting_unscoped(meeting_id)
        if meeting is not None and meeting.status == "processing":
            meeting.status = "ready"
        await self.db.commit()
        run = await self.repo.get_analysis_run(run.id)
        if run is None:
            raise SpeechError(404, "Meeting analysis run not found")
        return run

    async def handle_transcript_finalized(
        self,
        *,
        recording_id: str,
        user_id: str,
        transcript_id: str,
    ) -> MeetingAnalysisRun | None:
        if not settings.MEETING_ANALYSIS_AUTO_START:
            return None
        meeting = await self.repo.get_by_recording(recording_id, user_id)
        if meeting is None or meeting.deleted_at is not None:
            return None
        if meeting.status in {"cancelled", "deleted"}:
            return None
        recording = await self.speech.get_recording(
            recording_id, user_id, organization_id=meeting.organization_id
        )
        if recording is None or recording.mode != "meeting" or recording.status != "completed":
            return None
        if meeting.status == "recording":
            # Keep the durable event retryable until stop/finalize commits.
            raise SpeechError(409, "Meeting finalization is pending")
        transcript = await self.transcript(meeting.id, user_id, meeting.organization_id)
        if transcript["transcript_id"] != transcript_id:
            return None
        return await self.create_analysis_run(meeting.id, user_id, meeting.organization_id)

    async def publish_analysis(
        self,
        meeting: Meeting,
        analysis,
        segments: list[dict],
        *,
        transcript_version: int,
        commit: bool = True,
    ) -> tuple[list, list, list[dict]]:
        """Atomically publish one validated analysis snapshot."""
        version = await self.repo.next_analysis_version(meeting.id)
        await self.repo.supersede_unapproved(meeting.id, version)
        participants = await self.repo.list_participants(meeting.id)
        allowed_user_ids = await self._allowed_participant_ids(meeting, participants)
        meeting_date = meeting_local_date(
            meeting.started_at or meeting.created_at, meeting.timezone
        )
        decisions = await self._persist_analysis_decisions(
            meeting, analysis, segments, version, transcript_version
        )
        actions, unresolved = await self._persist_analysis_actions(
            meeting,
            analysis,
            segments,
            version,
            transcript_version=transcript_version,
            participants=participants,
            allowed_user_ids=allowed_user_ids,
            meeting_date=meeting_date,
        )
        await self._finalize_analysis_metadata(
            meeting, analysis, version, unresolved, commits=commit
        )
        return decisions, actions, unresolved

    async def _mark_analysis_unavailable(
        self, meeting: Meeting, reason: str, policy
    ) -> AnalyzeResponse:
        """Keep any previous successful analysis visible and fail truthfully."""

        metadata = dict(meeting.metadata_json or {})
        metadata["analysis_status"] = "degraded"
        metadata["analysis_source"] = "unavailable"
        metadata["analysis_reason"] = reason[:200]
        metadata["analysis_policy"] = policy.value
        meeting.metadata_json = metadata
        if meeting.status == "processing":
            meeting.status = "ready"
        await self.db.commit()
        existing_decisions = await self.repo.list_decisions(meeting.id)
        existing_actions = await self.repo.list_actions(meeting.id)
        return AnalyzeResponse(
            meeting_id=meeting.id,
            summary=meeting.summary or "Meeting analysis is currently unavailable.",
            decisions=[DecisionResponse.model_validate(d) for d in existing_decisions],
            actions=[ActionProposalResponse.model_validate(a) for a in existing_actions],
            open_questions=[],
            risks=[],
        )

    async def _allowed_participant_ids(self, meeting: Meeting, participants: list) -> set[str]:
        allowed = {meeting.user_id}
        for participant in participants:
            if participant.user_id:
                allowed.add(participant.user_id)
        if meeting.project_id:
            try:
                allowed &= await ProjectsService(self.db).filter_member_ids(
                    meeting.user_id, meeting.project_id, allowed
                )
            except ProjectError:
                allowed = {meeting.user_id}
        if meeting.organization_id:
            verified = set()
            for user_id in allowed:
                if await organization_role(self.db, meeting.organization_id, user_id):
                    verified.add(user_id)
            allowed = verified or {meeting.user_id}
        return allowed

    async def _document_is_live(self, document_id: str, user_id: str) -> bool:
        document = await RagDocumentService(self.db).repo.get_document(document_id, user_id=user_id)
        return bool(
            document is not None
            and document.deleted_at is None
            and document.status == "indexed"
            and document.current_revision_id is not None
        )

    async def index_transcript(
        self,
        meeting: Meeting,
        transcript: dict,
        segments: list[dict],
        *,
        propagate: bool = False,
    ) -> None:
        if not settings.RAG_ENABLED or not settings.MEETING_INDEX_TRANSCRIPTS:
            return
        metadata = meeting.metadata_json or {}
        transcript_version = transcript.get("transcript_version")
        existing_document_id = metadata.get("rag_document_id")
        existing_version = metadata.get("rag_transcript_version")
        if (
            isinstance(existing_document_id, str)
            and existing_document_id
            and existing_version == transcript_version
            and await self._document_is_live(existing_document_id, meeting.user_id)
        ):
            return
        policy = await resolve_for_organization(self.db, meeting.organization_id)
        if meeting.recording_id:
            recording = await self.speech.get_recording(
                meeting.recording_id,
                meeting.user_id,
                organization_id=meeting.organization_id,
            )
            if recording is not None:
                policy = strictest(policy, recording.processing_policy)
        if not allows_cloud_embeddings(policy) and provider_is_remote(
            settings.RAG_EMBEDDING_PROVIDER
        ):
            logger.info(
                "Skipping meeting transcript indexing under %s policy meeting=%s",
                policy.value,
                meeting.id,
            )
            return
        lines = [
            f"[{segment.get('id')} | {segment.get('start_ms')}-{segment.get('end_ms')}ms"
            f" | {segment.get('speaker') or segment.get('speaker_id') or 'unknown'}]"
            f" {segment.get('text')}"
            for segment in segments
        ]
        if not lines:
            return
        try:
            with use_policy(policy):
                document = await RagDocumentService(self.db).create_from_text(
                    user_id=meeting.user_id,
                    organization_id=meeting.organization_id,
                    title=f"Meeting transcript: {meeting.title}",
                    description=meeting.summary,
                    content="\n".join(lines),
                    content_type="text/plain",
                    filename=f"meeting-{meeting.id}.txt",
                    metadata={
                        "meeting_id": meeting.id,
                        "recording_id": meeting.recording_id,
                        "transcript_id": transcript.get("transcript_id"),
                        "transcript_version": transcript_version,
                        "project_id": meeting.project_id,
                        "organization_id": meeting.organization_id,
                    },
                )
            meeting.metadata_json = {
                **metadata,
                "rag_document_id": getattr(document, "id", None),
                "rag_transcript_version": transcript_version,
            }
            new_document_id = getattr(document, "id", None)
            if (
                isinstance(existing_document_id, str)
                and existing_document_id
                and existing_document_id != new_document_id
            ):
                try:
                    await RagDocumentService(self.db).ingestion.delete_document(
                        document_id=existing_document_id,
                        user_id=meeting.user_id,
                    )
                except Exception as exc:
                    if await self._document_is_live(existing_document_id, meeting.user_id):
                        if propagate:
                            raise SpeechError(
                                503,
                                "Previous meeting transcript index could not be invalidated",
                            ) from exc
                        logger.warning(
                            "Could not retire superseded meeting transcript document meeting=%s",
                            meeting.id,
                        )
        except Exception as exc:
            logger.warning("Meeting transcript RAG indexing failed meeting=%s", meeting.id)
            if propagate:
                raise SpeechError(
                    503,
                    "Meeting transcript indexing failed",
                ) from exc

    async def index_minutes(
        self,
        meeting: Meeting,
        analysis,
        *,
        transcript_version: int,
        analysis_run_id: str | None = None,
        propagate: bool = False,
    ) -> None:
        if (
            not settings.RAG_ENABLED
            or not settings.MEETING_INDEX_TRANSCRIPTS
            or not analysis.summary
        ):
            return
        metadata = dict(meeting.metadata_json or {})
        old_id = metadata.get("rag_minutes_document_id")
        if (
            isinstance(old_id, str)
            and old_id
            and metadata.get("rag_minutes_transcript_version") == transcript_version
            and (
                analysis_run_id is None
                or metadata.get("rag_minutes_analysis_run_id") == analysis_run_id
            )
            and await self._document_is_live(old_id, meeting.user_id)
        ):
            return
        policy = await resolve_for_organization(self.db, meeting.organization_id)
        if meeting.recording_id:
            recording = await self.speech.get_recording(
                meeting.recording_id,
                meeting.user_id,
                organization_id=meeting.organization_id,
            )
            if recording is not None:
                policy = strictest(policy, recording.processing_policy)
        if not allows_cloud_embeddings(policy) and provider_is_remote(
            settings.RAG_EMBEDDING_PROVIDER
        ):
            return
        lines = [f"# {meeting.title}", "", analysis.summary]
        if analysis.decisions:
            lines.extend(["", "## Decisions"])
            lines.extend(
                f"- [{decision.status}] {decision.title}"
                + (f" - {decision.rationale}" if decision.rationale else "")
                for decision in analysis.decisions
            )
        if analysis.commitments:
            lines.extend(["", "## Action proposals"])
            lines.extend(
                f"- [{commitment.status}] {commitment.title}"
                + (
                    f" (assignee: {commitment.assignee_mention})"
                    if commitment.assignee_mention
                    else ""
                )
                + (f" (due: {commitment.due_date_mention})" if commitment.due_date_mention else "")
                for commitment in analysis.commitments
            )
        if analysis.open_questions:
            lines.extend(["", "## Open questions"])
            lines.extend(f"- {question}" for question in analysis.open_questions)
        if analysis.risks:
            lines.extend(["", "## Risks"])
            lines.extend(f"- {risk}" for risk in analysis.risks)
        try:
            with use_policy(policy):
                document = await RagDocumentService(self.db).create_from_text(
                    user_id=meeting.user_id,
                    organization_id=meeting.organization_id,
                    title=f"Meeting minutes: {meeting.title}",
                    description=analysis.summary[:240],
                    content="\n".join(lines),
                    content_type="text/plain",
                    filename=f"meeting-minutes-{meeting.id}.txt",
                    metadata={
                        "source_type": "meeting_minutes",
                        "meeting_id": meeting.id,
                        "transcript_version": transcript_version,
                        "analysis_run_id": analysis_run_id,
                        "project_id": meeting.project_id,
                        "organization_id": meeting.organization_id,
                    },
                )
            new_document_id = getattr(document, "id", None)
            if isinstance(old_id, str) and old_id and old_id != new_document_id:
                try:
                    await RagDocumentService(self.db).ingestion.delete_document(
                        document_id=old_id, user_id=meeting.user_id
                    )
                except Exception as exc:
                    if await self._document_is_live(old_id, meeting.user_id):
                        if propagate:
                            raise SpeechError(
                                503, "Previous meeting minutes index could not be invalidated"
                            ) from exc
                        logger.warning(
                            "Could not retire previous meeting minutes document meeting=%s",
                            meeting.id,
                        )
            meeting.metadata_json = {
                **metadata,
                "rag_minutes_document_id": new_document_id,
                "rag_minutes_transcript_version": transcript_version,
                "rag_minutes_analysis_run_id": analysis_run_id,
            }
            await self.db.commit()
        except SpeechError:
            raise
        except Exception as exc:
            logger.warning("Meeting minutes indexing failed meeting=%s", meeting.id)
            if propagate:
                raise SpeechError(503, "Meeting minutes indexing failed") from exc

    async def _persist_analysis_decisions(
        self,
        meeting: Meeting,
        analysis,
        segments: list[dict],
        version: int,
        transcript_version: int,
    ) -> list:
        persisted = []
        seen: set[str] = set()
        for decision in analysis.decisions:
            try:
                evidence = validate_evidence(decision.evidence_ids, segments)
            except ValueError:
                continue
            decision_key = hashlib.sha256(
                f"{meeting.id}:{_normalize_title(decision.title)}".encode()
            ).hexdigest()[:32]
            if decision_key in seen:
                continue
            seen.add(decision_key)
            existing = await self.repo.get_decision_by_key(meeting.id, decision_key)
            if existing is not None:
                existing.title = decision.title[:255]
                existing.rationale = decision.rationale
                existing.status = decision.status
                existing.analysis_version = version
                existing.transcript_version = transcript_version
                existing.evidence_json = evidence
                persisted.append(existing)
                continue
            persisted.append(
                await self.repo.add_decision(
                    meeting,
                    title=decision.title[:255],
                    rationale=decision.rationale,
                    status=decision.status,
                    decision_key=decision_key,
                    transcript_version=transcript_version,
                    analysis_version=version,
                    evidence_json=evidence,
                )
            )
        return persisted

    async def _persist_analysis_actions(  # noqa: PLR0915
        self,
        meeting: Meeting,
        analysis,
        segments: list[dict],
        version: int,
        *,
        transcript_version: int = 0,
        participants: list,
        allowed_user_ids: set[str],
        meeting_date,
    ) -> tuple[list, list[dict]]:
        created = []
        unresolved: list[dict] = []
        position = 0
        seen: set[str] = set()
        existing_actions = await self.repo.list_actions(meeting.id)
        anchor_target_counts = Counter(
            (
                tuple(sorted(str(ref.segment_id) for ref in commitment.evidence)),
                (commitment.assignee_mention or commitment.speaker_label or "").casefold(),
            )
            for commitment in analysis.commitments
        )
        existing_by_anchor: dict[tuple[tuple[str, ...], str], MeetingActionProposal] = {}
        for existing_action in existing_actions:
            existing_evidence = [
                str(item.get("segment_id"))
                for item in (existing_action.evidence_json or [])
                if isinstance(item, dict) and item.get("segment_id")
            ]
            if existing_evidence:
                existing_by_anchor[
                    (
                        tuple(sorted(existing_evidence)),
                        existing_action.assignee_id or "",
                    )
                ] = existing_action
        for commitment in analysis.commitments:
            if commitment.status not in {"accepted", "suggested", "uncertain"}:
                unresolved.append(
                    {
                        "title": commitment.title,
                        "status": commitment.status,
                        "reason": f"Commitment status is {commitment.status}",
                    }
                )
                continue
            try:
                evidence = validate_evidence(commitment.evidence_ids, segments)
            except ValueError:
                unresolved.append(
                    {
                        "title": commitment.title,
                        "status": commitment.status,
                        "reason": "Invalid evidence",
                    }
                )
                continue
            assignee = resolve_assignee(
                speaker_label=commitment.speaker_label,
                first_person=commitment.first_person,
                assignee_mention=commitment.assignee_mention,
                participants=participants,
                allowed_user_ids=allowed_user_ids,
            )
            deadline = resolve_deadline(
                due_date_mention=commitment.due_date_mention,
                meeting_date=meeting_date,
            )
            if assignee.requires_review:
                unresolved.append(
                    {
                        "title": commitment.title,
                        "status": commitment.status,
                        "reason": assignee.reason,
                    }
                )
            if deadline.requires_review:
                unresolved.append(
                    {
                        "title": commitment.title,
                        "status": commitment.status,
                        "reason": deadline.reason,
                    }
                )
            evidence_ids = [item.segment_id for item in commitment.evidence]
            normalized_title = _normalize_title(commitment.title)
            anchor = "|".join(sorted(evidence_ids)) or normalized_title
            group = (
                tuple(sorted(str(item) for item in evidence_ids)),
                (commitment.assignee_mention or commitment.speaker_label or "").casefold(),
            )
            key_material = f"{meeting.id}:{anchor}:{assignee.user_id or ''}"
            if anchor_target_counts[group] > 1:
                key_material += f":{normalized_title}"
            key = hashlib.sha256(key_material.encode()).hexdigest()[:32]
            if key in seen:
                continue
            seen.add(key)
            parameters = {
                "action_type": "task.create",
                "title": commitment.title[:255],
                "description": commitment.description,
                "assignee_id": assignee.user_id,
                "priority": commitment.priority,
                "due_date": deadline.due_date.isoformat() if deadline.due_date else None,
                "project_id": meeting.project_id,
                "evidence_ids": evidence_ids,
            }
            parameters_hash = hashlib.sha256(
                json.dumps(parameters, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            resolution_status = (
                "needs_review"
                if commitment.status != "accepted"
                or assignee.requires_review
                or deadline.requires_review
                else "resolved"
            )
            existing = await self.repo.get_action_by_key(meeting.id, key)
            if existing is None:
                existing = existing_by_anchor.get(
                    (
                        tuple(sorted(str(item) for item in evidence_ids)),
                        assignee.user_id or "",
                    )
                )
            if existing is None and evidence_ids:
                protected_at_anchor = [
                    item
                    for item in existing_actions
                    if item.status in {"approved", "executing", "executed"}
                    and any(
                        isinstance(ref, dict) and ref.get("segment_id") == evidence_ids[0]
                        for ref in (item.evidence_json or [])
                    )
                ]
                if protected_at_anchor:
                    if len(protected_at_anchor) == 1:
                        created.append(protected_at_anchor[0])
                    unresolved.append(
                        {
                            "title": commitment.title,
                            "status": "needs_review",
                            "reason": (
                                "An existing approved or executed action uses this evidence; "
                                "review it before creating another"
                            ),
                        }
                    )
                    continue
            if existing is not None:
                previous_hash = existing.parameters_hash
                revision_before = max(existing.revision or 1, 1)
                unchanged = previous_hash == parameters_hash
                if existing.status == "declined":
                    unresolved.append(
                        {
                            "title": commitment.title,
                            "status": "declined",
                            "reason": (
                                "A human declined this commitment; it will not be resurrected"
                            ),
                        }
                    )
                    continue
                if existing.status == "executed":
                    if existing.assignee_id != assignee.user_id:
                        unresolved.append(
                            {
                                "title": commitment.title,
                                "status": "executed",
                                "reason": (
                                    "Executed commitment remains auditable; "
                                    "create a follow-up if it changed"
                                ),
                            }
                        )
                    created.append(existing)
                    continue
                if existing.status == "executing":
                    if existing.assignee_id != assignee.user_id:
                        unresolved.append(
                            {
                                "title": commitment.title,
                                "status": "executing",
                                "reason": (
                                    "Commitment is already executing; "
                                    "review the receipt before changing it"
                                ),
                            }
                        )
                    created.append(existing)
                    continue
                if existing.status == "approved" and not unchanged:
                    existing.status = "proposed"
                    existing.approved_by = None
                    existing.approved_at = None
                    existing.revision = max(existing.revision or 1, 1) + 1
                    unresolved.append(
                        {
                            "title": commitment.title,
                            "status": "needs_review",
                            "reason": "Changed commitment invalidated the previous approval",
                        }
                    )
                existing.analysis_version = version
                existing.transcript_version = transcript_version
                existing.evidence_json = evidence
                existing.parameters_json = parameters
                existing.parameters_hash = parameters_hash
                existing.resolution_status = resolution_status
                if previous_hash != parameters_hash and existing.revision == revision_before:
                    existing.revision = revision_before + 1
                created.append(existing)
                continue
            created.append(
                await self.repo.add_action(
                    meeting,
                    action_type="task.create",
                    title=commitment.title[:255],
                    description=commitment.description,
                    assignee_id=assignee.user_id,
                    priority=commitment.priority,
                    due_date=deadline.due_date,
                    status="proposed",
                    requires_approval=True,
                    action_key=key,
                    parameters_json=parameters,
                    parameters_hash=parameters_hash,
                    resolution_status=resolution_status,
                    analysis_version=version,
                    transcript_version=transcript_version,
                    evidence_json=evidence,
                    idempotency_key=key,
                    position=position,
                )
            )
            position += 1
        return created, unresolved

    async def approve(
        self,
        meeting_id: str,
        user_id: str,
        action_ids: list[str],
        organization_id: str | None = None,
        *,
        expected_revisions: dict[str, int] | None = None,
    ) -> list[ActionProposalResponse]:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if meeting.status not in {"ready", "completed"}:
            raise SpeechError(409, "Meeting analysis is not ready for action approval")
        if not expected_revisions:
            raise SpeechError(409, "Expected revisions are required to approve actions")
        actions = await self.repo.get_actions(meeting.id, action_ids, for_update=True)
        if expected_revisions is not None and (
            set(expected_revisions) != set(action_ids)
            or {action.id for action in actions} != set(action_ids)
            or any(
                expected_revisions[action.id] != max(action.revision or 1, 1) for action in actions
            )
        ):
            raise SpeechError(409, "Proposal changed since review; reload before approving")
        if not actions or {action.id for action in actions} != set(action_ids):
            raise SpeechError(404, "Action proposal not found")
        transcript = await self.transcript(meeting.id, user_id, organization_id)
        from backend.modules.agents.tools import build_default_tool_registry  # noqa: PLC0415

        registry = build_default_tool_registry()
        for action in actions:
            if action.status == "approved":
                if action.approved_at is not None and action.approved_at < datetime.now(
                    UTC
                ) - timedelta(hours=24):
                    raise SpeechError(409, "Approval expired; reload and review again")
                continue
            if action.status != "proposed" or action.resolution_status != "resolved":
                raise SpeechError(409, "Proposal needs review before approval")
            try:
                verify_action_evidence(action, transcript)
            except ValueError as exc:
                raise SpeechError(409, str(exc)) from exc
            tool_identifier = tool_identifier_for(action.action_type)
            if tool_identifier is None:
                raise SpeechError(422, "Unsupported meeting action")
            try:
                registered = registry.get(tool_identifier)
                parameters = action_parameters(action, meeting)
                parameters = (
                    TypeAdapter(registered.input_model)
                    .validate_python(parameters)
                    .model_dump(mode="json")
                )
            except Exception as exc:
                logger.warning("Meeting action parameters are invalid action=%s", action.id)
                raise SpeechError(422, "Meeting action parameters are invalid") from exc
            revision = max(action.revision or 1, 1)
            action_key = action.action_key or self._stable_action_key(meeting, action)
            action.action_key = action_key
            action.revision = revision
            action.parameters_json = parameters
            action.parameters_hash = parameters_hash(
                meeting_id=meeting.id,
                action_key=action_key,
                revision=revision,
                tool_identifier=tool_identifier,
                parameters=parameters,
            )
            action.status = "approved"
            action.approved_by = user_id
            action.approved_at = datetime.now(UTC)
        await self.db.commit()
        await self.queue_meeting_memory(meeting, (), actions)
        return [ActionProposalResponse.model_validate(action) for action in actions]

    async def decline(
        self,
        meeting_id: str,
        user_id: str,
        action_ids: list[str],
        organization_id: str | None = None,
        *,
        expected_revisions: dict[str, int] | None = None,
    ) -> list[ActionProposalResponse]:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if not expected_revisions:
            raise SpeechError(409, "Expected revisions are required to decline actions")
        actions = await self.repo.get_actions(meeting.id, action_ids, for_update=True)
        if (
            set(expected_revisions) != set(action_ids)
            or {action.id for action in actions} != set(action_ids)
            or any(
                expected_revisions[action.id] != max(action.revision or 1, 1) for action in actions
            )
        ):
            raise SpeechError(409, "Proposal changed since review; reload before declining")
        for action in actions:
            if action.status in {"executed", "executing", "declined"}:
                continue
            action.status = "declined"
            action.approved_by = None
            action.approved_at = None
        await self.db.commit()
        return [ActionProposalResponse.model_validate(action) for action in actions]

    async def _review_action_project(self, meeting, action, changes: dict, user_id: str):
        project_id = changes.get(
            "project_id", (action.parameters_json or {}).get("project_id", meeting.project_id)
        )
        if "project_id" not in changes:
            return project_id
        if action.action_type != "task.create" or not project_id:
            raise SpeechError(422, "Select a project for this task proposal")
        try:
            projects = ProjectsService(self.db)
            project = await projects.get_project(user_id, project_id)
        except ProjectError as exc:
            raise SpeechError(403, "Project is not accessible") from exc
        membership = await projects.repo.get_membership(project_id, user_id)
        if membership is None or membership.role not in {"owner", "editor"}:
            raise SpeechError(403, "Project edit permission is required")
        if getattr(project, "organization_id", None) != meeting.organization_id:
            raise SpeechError(403, "Project must belong to the meeting organization")
        return project_id

    async def update_action(
        self,
        meeting_id: str,
        action_id: str,
        user_id: str,
        payload,
        organization_id: str | None = None,
    ) -> ActionProposalResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        actions = await self.repo.get_actions(meeting.id, [action_id], for_update=True)
        if not actions:
            raise SpeechError(404, "Action proposal not found")
        action = actions[0]
        if action.status not in {"proposed", "approved"}:
            raise SpeechError(409, "Proposal cannot be edited in its current state")
        changes = payload.model_dump(exclude_unset=True)
        expected_revision = changes.pop("expected_revision")
        if expected_revision != max(action.revision or 1, 1):
            raise SpeechError(409, "Proposal changed since review; reload before editing")
        reviewed = changes.pop("reviewed", False)
        if not changes and not reviewed:
            return ActionProposalResponse.model_validate(action)
        title = changes.get("title", action.title)
        priority = changes.get("priority", action.priority)
        assignee_id = changes.get("assignee_id", action.assignee_id)
        project_id = await self._review_action_project(meeting, action, changes, user_id)
        if not title or not str(title).strip():
            raise SpeechError(422, "Title cannot be empty")
        if priority not in {"low", "medium", "high"}:
            raise SpeechError(422, "Priority is invalid")
        if assignee_id:
            assignee = await get_user(self.db, assignee_id)
            if assignee is None:
                raise SpeechError(422, "Assignee is not an authorized user")
            if project_id and not await has_project_membership(self.db, project_id, assignee_id):
                raise SpeechError(422, "Assignee is not a member of the selected project")
        candidate = SimpleNamespace(
            action_type=action.action_type,
            title=str(title)[:255],
            description=changes.get("description", action.description),
            priority=priority,
            due_date=changes.get("due_date", action.due_date),
            assignee_id=assignee_id,
            parameters_json={**(action.parameters_json or {}), **changes},
        )
        tool_identifier = tool_identifier_for(action.action_type)
        parameters = action_parameters(candidate, meeting)
        if tool_identifier is not None:
            from backend.modules.agents.tools import (  # noqa: PLC0415
                build_default_tool_registry,
            )

            try:
                registered = build_default_tool_registry().get(tool_identifier)
                parameters = (
                    TypeAdapter(registered.input_model)
                    .validate_python(parameters)
                    .model_dump(mode="json")
                )
            except Exception as exc:
                raise SpeechError(422, "Meeting action parameters are invalid") from exc
        for field, value in changes.items():
            if field != "project_id":
                setattr(action, field, value)
        action.revision = max(action.revision or 1, 1) + 1
        action.status = "proposed"
        action.approved_by = None
        action.approved_at = None
        if reviewed:
            action.resolution_status = "resolved"
        if tool_identifier is not None:
            action.parameters_json = parameters
            action.parameters_hash = parameters_hash(
                meeting_id=meeting.id,
                action_key=action.action_key or self._stable_action_key(meeting, action),
                revision=action.revision,
                tool_identifier=tool_identifier,
                parameters=parameters,
            )
        await self.db.commit()
        return ActionProposalResponse.model_validate(action)

    async def execute(  # noqa: PLR0915
        self,
        meeting_id: str,
        actor: Principal,
        action_ids: list[str],
        idempotency_key: str | None = None,
        organization_id: str | None = None,
        expected_revisions: dict[str, int] | None = None,
    ) -> ExecuteActionsResponse:
        meeting = await self._owned(meeting_id, actor.id, organization_id)
        if meeting.status not in {"ready", "completed"}:
            raise SpeechError(409, "Meeting analysis is not ready for action execution")
        request, replay = await self._claim_execution_request(
            meeting, actor, action_ids, idempotency_key, expected_revisions
        )
        if replay is not None:
            return replay
        actions = await self.repo.get_actions(meeting.id, action_ids)
        requires_execution = any(action.status in {"approved", "executing"} for action in actions)
        if (requires_execution and not expected_revisions) or (
            expected_revisions is not None
            and (
                set(expected_revisions) != set(action_ids)
                or {action.id for action in actions} != set(action_ids)
                or any(
                    expected_revisions[action.id] != max(action.revision or 1, 1)
                    for action in actions
                )
            )
        ):
            if request is not None:
                request.status = "failed"
                await self.db.commit()
            raise SpeechError(409, "Proposal changed since review; reload before executing")
        actions.sort(key=lambda item: 0 if item.action_type == "project.create" else 1)
        from backend.modules.agents.tools import build_default_tool_registry  # noqa: PLC0415

        registry = build_default_tool_registry()
        executed: list[MeetingActionProposal] = []
        skipped: list[str] = []
        failed: list[str] = []
        transcript: dict | None = None
        for action in actions:
            tool_identifier = tool_identifier_for(action.action_type)
            if action.status == "executed":
                skipped.append(action.id)
                continue
            if action.status not in {"approved", "executing"}:
                failed.append(action.id)
                continue
            if action.resolution_status != "resolved" or action.approved_by != actor.id:
                failed.append(action.id)
                continue
            if action.approved_at is None or action.approved_at < datetime.now(UTC) - timedelta(
                hours=24
            ):
                failed.append(action.id)
                continue
            if tool_identifier is None:
                failed.append(action.id)
                continue
            try:
                registered = registry.get(tool_identifier)
                parameters = (
                    TypeAdapter(registered.input_model)
                    .validate_python(action_parameters(action, meeting))
                    .model_dump(mode="json")
                )
            except Exception:
                failed.append(action.id)
                continue
            revision = max(action.revision or 1, 1)
            tenant_id = meeting.organization_id or actor.id
            execution_key = build_execution_key(
                meeting_id=meeting.id,
                action_id=action.action_key or action.id,
                revision=revision,
                tool_identifier=tool_identifier,
                parameters=parameters,
                tenant_id=tenant_id,
                actor_id=actor.id,
                tool_version=registered.definition.version,
            )
            if action.status == "executing":
                workflow = await self.db.scalar(
                    select(AiWorkflowRun).where(AiWorkflowRun.idempotency_key == execution_key)
                )
                if workflow is None:
                    if action.updated_at and datetime.now(UTC) - action.updated_at < timedelta(
                        minutes=5
                    ):
                        skipped.append(action.id)
                    else:
                        action.status = "failed"
                        await self.db.commit()
                        failed.append(action.id)
                    continue
                if workflow.user_id != actor.id or workflow.tenant_id != tenant_id:
                    action.status = "failed"
                    await self.db.commit()
                    failed.append(action.id)
                    continue
                ledger = PostgresExecutionLedger(workflow_id=workflow.id)
                cached = await ledger.get(execution_key)
                if cached is not None:
                    reference = execution_reference(cached.output) or ""
                    action.status = "executed"
                    action.execution_ref = reference
                    await self.db.commit()
                    executed.append(action)
                elif workflow.status in {"running", "pending", "awaiting_approval"}:
                    # Another worker may still be executing this exact action.
                    skipped.append(action.id)
                else:
                    action.status = "failed"
                    await self.db.commit()
                    failed.append(action.id)
                continue
            if not action.evidence_json or action.parameters_hash is None:
                failed.append(action.id)
                continue
            action_key = action.action_key or self._stable_action_key(meeting, action)
            action.action_key = action_key
            expected_hash = parameters_hash(
                meeting_id=meeting.id,
                action_key=action_key,
                revision=revision,
                tool_identifier=tool_identifier,
                parameters=parameters,
            )
            if expected_hash != action.parameters_hash:
                failed.append(action.id)
                continue
            if transcript is None:
                transcript = await self.transcript(meeting.id, actor.id, organization_id)
            try:
                verify_action_evidence(action, transcript)
            except ValueError:
                failed.append(action.id)
                continue
            if not await self.repo.claim_action(
                meeting.id,
                action.id,
                revision=revision,
                parameters_hash=expected_hash,
                approved_by=actor.id,
                approval_cutoff=datetime.now(UTC) - timedelta(hours=24),
            ):
                failed.append(action.id)
                continue
            await self.db.commit()
            try:
                registry_hash = immutable_action_hash(
                    tool_identifier=tool_identifier,
                    tool_version=registered.definition.version,
                    parameters=parameters,
                    tenant_id=tenant_id,
                    organization_id=meeting.organization_id,
                    run_id=execution_key,
                )
                workflow, approval = await self._ensure_action_workflow(
                    meeting=meeting,
                    action=action,
                    actor=actor,
                    execution_key=execution_key,
                    tool_identifier=tool_identifier,
                    tool_version=registered.definition.version,
                    revision=revision,
                    parameters=parameters,
                    parameters_hash=registry_hash,
                )
                context = ToolExecutionContext(
                    user_id=actor.id,
                    tenant_id=tenant_id,
                    organization_id=meeting.organization_id,
                    run_id=execution_key,
                    permissions=frozenset({"ai.tool.read", "ai.tool.write"}),
                    is_admin=actor.is_admin,
                    approved_action_hashes=frozenset({registry_hash}),
                )
                ledger = PostgresExecutionLedger(workflow_id=workflow.id, approval_id=approval.id)

                async def invoke(
                    bound,
                    _tool_identifier=tool_identifier,
                    _parameters=parameters,
                    _execution_key=execution_key,
                ):
                    return await registry.execute(
                        _tool_identifier,
                        _parameters,
                        bound,
                        idempotency_key=_execution_key,
                    )

                result = await ledger.execute(
                    idempotency_key=execution_key,
                    definition=registered.definition,
                    context=context,
                    call=invoke,
                )
                reference = execution_reference(result.output) or ""
                action.status = "executed"
                action.execution_ref = reference
                if action.action_type == "project.create" and reference and not meeting.project_id:
                    meeting.project_id = reference
                workflow.status = "completed"
                workflow.completed_at = datetime.now(UTC)
                approval.status = "completed"
                await self.db.commit()
            except Exception:
                logger.error("Meeting action execution failed action=%s", action.id)
                await self.db.rollback()
                failed_actions = await self.repo.get_actions(meeting.id, [action.id])
                if failed_actions:
                    failed_actions[0].status = "failed"
                workflow = await self.db.scalar(
                    select(AiWorkflowRun).where(AiWorkflowRun.idempotency_key == execution_key)
                )
                if workflow is not None:
                    workflow.status = "failed"
                    workflow.last_error = "Meeting action execution failed"
                await self.db.commit()
                failed.append(action.id)
                continue
            executed.append(action)
        by_id = {action.id: action for action in actions}
        outcomes: list[MeetingActionOutcome] = [
            MeetingActionOutcome(
                action_id=action.id,
                status="executed",
                execution_ref=getattr(action, "execution_ref", None),
            )
            for action in executed
        ]
        for action_id in skipped:
            action = by_id.get(action_id)
            outcomes.append(
                MeetingActionOutcome(
                    action_id=action_id,
                    status=(
                        "already_executed"
                        if action is not None and action.status == "executed"
                        else "running"
                    ),
                    execution_ref=(
                        getattr(action, "execution_ref", None) if action is not None else None
                    ),
                    retryable=False,
                )
            )
        for action_id in failed:
            action = by_id.get(action_id)
            status = "failed"
            error_code = "execution_failed"
            retryable = True
            if action is not None and action.status in {"proposed", "approved"}:
                status, error_code, retryable = (
                    "requires_review",
                    "revision_or_evidence_changed",
                    False,
                )
            elif action is not None and action.status == "executing":
                status, error_code, retryable = ("running", "execution_in_progress", False)
            outcomes.append(
                MeetingActionOutcome(
                    action_id=action_id,
                    status=status,
                    error_code=error_code,
                    execution_ref=(
                        getattr(action, "execution_ref", None) if action is not None else None
                    ),
                    retryable=retryable,
                )
            )
        response = ExecuteActionsResponse(
            executed=[ActionProposalResponse.model_validate(a) for a in executed],
            skipped=skipped,
            failed=failed,
            outcomes=outcomes,
        )
        if request is not None:
            request.status = "completed"
            request.completed_at = datetime.now(UTC)
            request.checkpoint_json = {"response": response.model_dump(mode="json")}
            await self.db.commit()
        return response

    async def _claim_execution_request(
        self,
        meeting: Meeting,
        actor: Principal,
        action_ids: list[str],
        client_key: str | None,
        expected_revisions: dict[str, int] | None,
    ) -> tuple[AiWorkflowRun | None, ExecuteActionsResponse | None]:
        if not client_key:
            return None, None
        tenant_id = meeting.organization_id or actor.id
        key = build_request_key(
            meeting_id=meeting.id,
            tenant_id=tenant_id,
            actor_id=actor.id,
            client_key=client_key,
        )
        contents = {"action_ids": sorted(action_ids), "expected_revisions": expected_revisions}
        inserted_id = await self.db.scalar(
            insert(AiWorkflowRun)
            .values(
                id=str(uuid4()),
                user_id=actor.id,
                tenant_id=tenant_id,
                idempotency_key=key,
                status="running",
                state_json=contents,
                checkpoint_json={},
            )
            .on_conflict_do_nothing(index_elements=[AiWorkflowRun.idempotency_key])
            .returning(AiWorkflowRun.id)
        )
        request = await self.db.scalar(
            select(AiWorkflowRun).where(AiWorkflowRun.idempotency_key == key).with_for_update()
        )
        if request is None:
            raise SpeechError(409, "Execution request could not be claimed")
        if request.state_json != contents:
            raise SpeechError(409, "Idempotency key was already used for a different request")
        cached = (request.checkpoint_json or {}).get("response")
        if request.status == "completed" and cached is not None:
            await self.db.commit()
            return request, ExecuteActionsResponse.model_validate(cached)
        if request.status == "completed":
            raise SpeechError(409, "Execution outcome is unavailable")
        if (
            inserted_id is None
            and request.status == "running"
            and request.updated_at >= datetime.now(UTC) - timedelta(minutes=10)
        ):
            raise SpeechError(409, "Execution request is already running")
        # A stale request can resume; each action has its own durable claim.
        request.status = "running"
        request.updated_at = datetime.now(UTC)
        await self.db.commit()
        return request, None

    async def _ensure_action_workflow(
        self,
        *,
        meeting: Meeting,
        action: MeetingActionProposal,
        actor: Principal,
        execution_key: str,
        tool_identifier: str,
        tool_version: int,
        revision: int,
        parameters: dict,
        parameters_hash: str,
    ) -> tuple[AiWorkflowRun, AiToolApproval]:
        workflow = await self.db.scalar(
            select(AiWorkflowRun).where(AiWorkflowRun.idempotency_key == execution_key)
        )
        if workflow is None:
            workflow = AiWorkflowRun(
                user_id=actor.id,
                tenant_id=meeting.organization_id or actor.id,
                status="running",
                current_step=0,
                state_json={
                    "meeting_id": meeting.id,
                    "action_id": action.id,
                    "action_key": action.action_key,
                    "revision": revision,
                    "tool_identifier": tool_identifier,
                    "parameters": parameters,
                },
                checkpoint_json={},
                idempotency_key=execution_key,
            )
            self.db.add(workflow)
            await self.db.flush()
        else:
            workflow.status = "running"
            workflow.last_error = None
        approval = await self.db.scalar(
            select(AiToolApproval).where(
                AiToolApproval.workflow_run_id == workflow.id,
                AiToolApproval.parameters_hash == parameters_hash,
            )
        )
        if approval is None:
            approval = AiToolApproval(
                workflow_run_id=workflow.id,
                tool_identifier=tool_identifier,
                tool_version=tool_version,
                parameters_hash=parameters_hash,
                tenant_id=meeting.organization_id or actor.id,
                execution_context_hash=parameters_hash,
                status="approved",
                expires_at=datetime.now(UTC) + timedelta(minutes=10),
                approved_by_user_id=actor.id,
                decided_at=datetime.now(UTC),
            )
            self.db.add(approval)
        else:
            approval.status = "approved"
            approval.approved_by_user_id = actor.id
        await self.db.commit()
        return workflow, approval

    @staticmethod
    def _stable_action_key(meeting: Meeting, action: MeetingActionProposal) -> str:
        evidence = [
            str(item.get("segment_id"))
            for item in (action.evidence_json or [])
            if isinstance(item, dict) and item.get("segment_id")
        ]
        anchor = evidence[0] if evidence else action.id
        return hashlib.sha256(
            f"{meeting.id}:{anchor}:{action.assignee_id or ''}".encode()
        ).hexdigest()[:32]

    async def ask(
        self,
        meeting_id: str,
        user_id: str,
        question: str,
        organization_id: str | None = None,
    ) -> AskMeetingResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if meeting.status in {"recording", "processing"}:
            raise SpeechError(409, "Wait for the meeting transcript to be finalized")
        transcript = await self.transcript(meeting_id, user_id, organization_id)
        segment_index = {str(segment["id"]): segment for segment in transcript["segments"]}
        transcript_version = int(transcript.get("transcript_version") or 0)
        document_id = (meeting.metadata_json or {}).get("rag_document_id")
        degraded = False
        if (
            settings.RAG_ENABLED
            and isinstance(document_id, str)
            and document_id
            and await self._document_is_live(document_id, user_id)
        ):
            try:
                policy = await resolve_for_organization(self.db, meeting.organization_id)
                if meeting.recording_id:
                    recording = await self.speech.get_recording(
                        meeting.recording_id,
                        user_id,
                        organization_id=meeting.organization_id,
                    )
                    if recording is not None:
                        policy = strictest(policy, recording.processing_policy)
                with use_policy(policy):
                    outcome = await RagPipelineService(self.db).retrieval.retrieve(
                        RetrievalRequest(
                            query=question,
                            user_id=user_id,
                            project_id=meeting.project_id,
                            top_k=5,
                            filters={
                                "document_ids": [document_id],
                                "organization_scoped": True,
                                "organization_id": meeting.organization_id,
                            },
                            organization_id=meeting.organization_id,
                            organization_scoped=True,
                        )
                    )
            except Exception:
                outcome = None
                degraded = True
            if outcome is not None and outcome.chunks:
                citations = self._ask_citations(
                    outcome.chunks,
                    segment_index,
                    transcript,
                )
                if citations:
                    answer = " ".join(
                        str(segment.get("text") or "")
                        for citation in citations
                        for segment in [segment_index[citation["segment_id"]]]
                    )
                    return AskMeetingResponse(
                        answer=answer[:4000],
                        mode="excerpts",
                        citations=citations[:5],
                    )
        terms = {
            term
            for term in re.findall(
                r"\w{2,}",
                unicodedata.normalize("NFKC", question.casefold()),
            )
            if len(term) >= _MIN_QUERY_TERM_CHARS
        }
        scored = []
        for segment in transcript["segments"]:
            text = str(segment.get("text") or "")
            overlap = sum(1 for term in terms if term in text.casefold())
            if overlap:
                scored.append((overlap, segment))
        scored.sort(key=lambda item: item[0], reverse=True)
        if not scored:
            return AskMeetingResponse(
                answer="No relevant transcript segment was found.",
                mode="degraded" if degraded else "no_evidence",
            )
        citations = [
            {
                "segment_id": segment.get("id"),
                "start_ms": segment.get("start_ms"),
                "end_ms": segment.get("end_ms"),
                "text": segment.get("text"),
                "transcript_id": transcript.get("transcript_id"),
                "transcript_version": transcript_version,
            }
            for _, segment in scored[:3]
        ]
        return AskMeetingResponse(
            answer=" ".join(str(segment.get("text")) for _, segment in scored[:3]),
            mode="excerpts",
            citations=citations,
        )

    @staticmethod
    def _ask_citations(chunks, segment_index: dict[str, dict], transcript: dict) -> list[dict]:
        citations: list[dict] = []
        seen: set[str] = set()
        for chunk in chunks:
            chunk_text = str(getattr(chunk, "content", "") or "")
            for line in chunk_text.splitlines():
                if not line.startswith("["):
                    continue
                header, _, text = line.partition("] ")
                parts = header.removeprefix("[").split("|")
                if len(parts) < _MIN_EVIDENCE_PARTS:
                    continue
                segment_id = parts[0].strip()
                segment = segment_index.get(segment_id)
                if segment is None or segment_id in seen:
                    continue
                seen.add(segment_id)
                citations.append(
                    {
                        "segment_id": segment_id,
                        "start_ms": segment.get("start_ms"),
                        "end_ms": segment.get("end_ms"),
                        "text": text or segment.get("text"),
                        "transcript_id": transcript.get("transcript_id"),
                        "transcript_version": transcript.get("transcript_version", 0),
                    }
                )
            for segment_id, segment in segment_index.items():
                if segment_id in seen:
                    continue
                segment_text = str(segment.get("text") or "").strip()
                if segment_text and segment_text in chunk_text:
                    seen.add(segment_id)
                    citations.append(
                        {
                            "segment_id": segment_id,
                            "start_ms": segment.get("start_ms"),
                            "end_ms": segment.get("end_ms"),
                            "text": segment_text,
                            "transcript_id": transcript.get("transcript_id"),
                            "transcript_version": transcript.get("transcript_version", 0),
                        }
                    )
        return citations

    async def _refresh_processing_state(
        self, meeting: Meeting, user_id: str
    ) -> RecordingSummary | None:
        if not meeting.recording_id:
            return None
        recording = await self.speech.get_recording(
            meeting.recording_id, user_id, organization_id=meeting.organization_id
        )
        if meeting.status != "processing":
            return recording
        if recording is None:
            meeting.status = "failed"
        elif recording.status == "completed":
            meeting.status = "ready"
        elif recording.status == "failed":
            meeting.status = "failed"
        else:
            return recording
        await self.db.commit()
        return recording

    @staticmethod
    def _processing_status(
        meeting: Meeting,
        recording: RecordingSummary | None,
        job: SpeechJobSummary | None,
        run: MeetingAnalysisRun | None,
    ) -> MeetingProcessingStatus:
        version = recording.transcript_version if recording else 0
        current_run = run if run and run.transcript_version == version and version > 0 else None
        analysis_expected = bool(
            version
            and recording
            and recording.status == "completed"
            and meeting.status in {"ready", "completed"}
            and settings.MEETING_ANALYSIS_ENABLED
            and settings.MEETING_ANALYSIS_AUTO_START
            and current_run is None
        )
        error_code = recording.error_code if recording else None
        stage = "scheduled"
        if meeting.status == "recording":
            stage = "recording"
        elif recording and recording.status == "failed":
            stage = "no_speech" if error_code == "no_speech" else "failed"
        elif recording and recording.status == "cancelled":
            stage = "cancelled"
        elif current_run and current_run.status in {"queued", "running", "retry"}:
            stage = "analyzing"
        elif current_run and current_run.status == "completed":
            stage = "completed"
        elif current_run and current_run.status in {"failed", "cancelled"}:
            stage = current_run.status
            error_code = "analysis_failed" if stage == "failed" else None
        elif version:
            stage = "transcript_ready"
        elif recording and recording.status == "transcribing":
            stage = "transcribing"
        elif recording and recording.status in {"queued", "finalized"}:
            stage = "queued"
        elif meeting.status == "failed":
            stage = "failed"
        return MeetingProcessingStatus(
            stage=stage,
            speech_job_id=job.id if job else None,
            analysis_run_id=run.id if run else None,
            retryable=stage == "failed" and bool(current_run),
            error_code=error_code,
            transcript_available=version > 0,
            transcript_version=version,
            analysis_expected=analysis_expected,
        )

    async def _owned(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> Meeting:
        meeting = await self.repo.get(meeting_id, user_id, organization_id=organization_id)
        if meeting is None:
            raise SpeechError(404, "Meeting not found")
        return meeting
