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
from datetime import UTC, datetime, timedelta
from typing import cast

from backend.core.config import settings
from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderRequest, AiTaskType
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.models import AiToolApproval, AiToolExecution, AiWorkflowRun
from backend.modules.identity.models import User
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.identity.repository import IdentityRepository
from backend.modules.meetings.models import Meeting, MeetingActionProposal
from backend.modules.meetings.repository import MeetingsRepository
from backend.modules.meetings.schemas import (
    ActionProposalResponse,
    AnalyzeResponse,
    AskMeetingResponse,
    DecisionResponse,
    ExecuteActionsResponse,
    MeetingCreate,
    MeetingDetail,
    MeetingResponse,
    ParticipantCreate,
    ParticipantResponse,
)
from backend.modules.projects.schemas import ProjectTaskCreate, TaskPriority
from backend.modules.projects.service import ProjectsService
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository
from backend.modules.speech.schemas import RecordingCreate
from backend.modules.speech.service import SpeechService
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

_DECISION_MARKERS = ("decide", "decided", "agreed", "we will", "approved", "rejected")
_ACTION_MARKERS = ("need to", "should", "must", "will ", "action item", "todo", "follow up")
_MIN_QUERY_TERM_CHARS = 3
_UNPROCESSABLE_STATUS = 422


def _chunk_segments(segments: list[dict], *, max_chars: int = 12000) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    current: list[dict] = []
    size = 0
    for segment in segments:
        text = str(segment.get("text") or "")
        if current and size + len(text) > max_chars:
            chunks.append(current)
            current = []
            size = 0
        current.append(segment)
        size += len(text) + 64
    if current:
        chunks.append(current)
    return chunks


def _summary(segments: list[dict]) -> str:
    text = " ".join(segment.get("text", "") for segment in segments[:8]).strip()
    return text[:2000] or "No transcript content was available."


def _decision_title(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned[:240] or "Decision"


def _evidence(segment: dict) -> list[dict]:
    return [
        {
            "segment_id": segment.get("id"),
            "start_ms": segment.get("start_ms"),
            "end_ms": segment.get("end_ms"),
            "text": segment.get("text"),
        }
    ]


class _LlmDecision(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    status: str = Field(default="proposed", max_length=24)
    rationale: str | None = Field(default=None, max_length=4000)
    evidence_segment_ids: list[str] = Field(default_factory=list, max_length=20)


class _LlmAction(BaseModel):
    type: str = Field(default="task.create", max_length=32)
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    priority: str = Field(default="medium", max_length=16)
    evidence_segment_ids: list[str] = Field(default_factory=list, max_length=20)


class _LlmAnalysis(BaseModel):
    summary: str = Field(default="", max_length=4000)
    decisions: list[_LlmDecision] = Field(default_factory=list, max_length=50)
    commitments: list[_LlmAction] = Field(default_factory=list, max_length=50)
    actions: list[_LlmAction] = Field(default_factory=list, max_length=50)
    rejected_or_superseded: list[_LlmDecision] = Field(default_factory=list, max_length=20)
    open_questions: list[str] = Field(default_factory=list, max_length=20)
    risks: list[str] = Field(default_factory=list, max_length=20)


class MeetingsService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = MeetingsRepository(db)
        self.speech = SpeechRepository(db)
        self.users = IdentityRepository(db)
        self.organizations = OrganizationsRepository(db)

    async def create(
        self, *, user_id: str, organization_id: str | None, payload: MeetingCreate
    ) -> MeetingResponse:
        if payload.recording_id:
            recording = await self.speech.get_recording(payload.recording_id, user_id)
            if recording is None:
                raise SpeechError(404, "Recording not found")
            if (
                organization_id
                and recording.organization_id
                and recording.organization_id != organization_id
            ):
                raise SpeechError(403, "Recording belongs to another organization")
        if payload.project_id:
            try:
                await ProjectsService(self.db).get_project(user_id, payload.project_id)
            except HTTPException as exc:
                raise SpeechError(404, "Project not found") from exc
        meeting = await self.repo.create(
            user_id=user_id,
            organization_id=organization_id,
            project_id=payload.project_id,
            recording_id=payload.recording_id,
            title=payload.title,
            language=payload.language,
            metadata_json=payload.metadata,
        )
        await self.db.commit()
        return MeetingResponse.model_validate(meeting)

    async def get(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> MeetingDetail:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        return MeetingDetail(
            **MeetingResponse.model_validate(meeting).model_dump(),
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

    async def start(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> MeetingResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if not meeting.recording_id:
            recording = await SpeechService(self.db).create_recording(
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

    async def stop(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> MeetingResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        meeting.ended_at = datetime.now(UTC)
        if meeting.recording_id:
            try:
                await SpeechService(self.db).finalize(
                    recording_id=meeting.recording_id,
                    user_id=user_id,
                    organization_id=meeting.organization_id,
                    transcribe=True,
                )
                meeting.status = "processing"
            except SpeechError as exc:
                if exc.status_code != _UNPROCESSABLE_STATUS:
                    raise
                meeting.status = "completed"
        else:
            meeting.status = "completed"
        await self.db.commit()
        return MeetingResponse.model_validate(meeting)

    async def add_participant(
        self,
        meeting_id: str,
        user_id: str,
        payload: ParticipantCreate,
        organization_id: str | None = None,
    ) -> ParticipantResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if payload.user_id:
            participant_user = await self.users.get_user_by_id(payload.user_id)
            if participant_user is None:
                raise SpeechError(404, "Participant user not found")
            if meeting.organization_id and not await self.organizations.get_membership(
                meeting.organization_id, payload.user_id
            ):
                raise SpeechError(403, "Participant is outside the meeting organization")
        participant = await self.repo.add_participant(
            meeting,
            display_name=payload.display_name,
            speaker_label=payload.speaker_label,
            user_id=payload.user_id,
            role=payload.role,
        )
        await self.db.commit()
        return ParticipantResponse.model_validate(participant)

    async def transcript(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> dict:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        if not meeting.recording_id:
            raise SpeechError(422, "Meeting has no recording")
        detail = await SpeechService(self.db).get_recording(meeting.recording_id, user_id)
        if (
            meeting.organization_id
            and detail.organization_id
            and detail.organization_id != meeting.organization_id
        ):
            raise SpeechError(403, "Recording belongs to another organization")
        if not detail.transcripts:
            raise SpeechError(422, "Transcript is not ready")
        latest = max(detail.transcripts, key=lambda item: item.version)
        return {
            "meeting_id": meeting.id,
            "recording_id": meeting.recording_id,
            "transcript_id": latest.id,
            "text": latest.text,
            "language": latest.language,
            "segments": [
                {
                    "id": segment.id,
                    "start_ms": segment.start_ms,
                    "end_ms": segment.end_ms,
                    "text": segment.text,
                    "speaker_id": segment.speaker_id,
                }
                for segment in latest.segments
            ],
        }

    async def analyze(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> AnalyzeResponse:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        transcript = await self.transcript(meeting_id, user_id)
        segments = transcript["segments"]
        version = await self.repo.next_analysis_version(meeting.id)
        await self.repo.supersede_unapproved(meeting.id, version)
        analysis = None
        if settings.AI_ENABLED:
            try:
                analysis = await self._llm_analysis(segments)
            except Exception:
                logger.warning("Meeting LLM analysis failed; using deterministic fallback")
        if analysis is None:
            summary = _summary(segments)
            decisions = await self._extract_decisions(meeting, segments, version)
            actions = await self._extract_actions(meeting, segments, version)
            meeting.metadata_json = {
                **(meeting.metadata_json or {}),
                "analysis_source": "fallback",
            }
        else:
            summary = analysis.summary
            decisions = await self._persist_llm_decisions(meeting, analysis, segments, version)
            actions = await self._persist_llm_actions(meeting, analysis, segments, version)
            meeting.metadata_json = {
                **(meeting.metadata_json or {}),
                "analysis_source": "llm",
                "analysis": {
                    "open_questions": analysis.open_questions,
                    "risks": analysis.risks,
                },
            }
        meeting.summary = summary
        meeting.status = "completed"
        await self.db.commit()
        return AnalyzeResponse(
            meeting_id=meeting.id,
            summary=summary,
            decisions=[DecisionResponse.model_validate(d) for d in decisions],
            actions=[ActionProposalResponse.model_validate(a) for a in actions],
            open_questions=analysis.open_questions if analysis else [],
            risks=analysis.risks if analysis else [],
        )

    async def _llm_analysis(self, segments: list[dict]) -> _LlmAnalysis:
        gateway = AiModelGateway()
        provider, _spec, model = gateway.select(AiTaskType.STRUCTURED)
        merged = _LlmAnalysis(summary="")
        for chunk in _chunk_segments(segments):
            lines = [
                f"[{segment.get('id')}] {segment.get('start_ms')}-"
                f"{segment.get('end_ms')}ms: {segment.get('text')}"
                for segment in chunk
            ]
            response = await gateway.generate(
                AiProviderRequest(
                    model=model,
                    messages=[
                        AiMessage(
                            role=AiMessageRole.SYSTEM,
                            content=(
                                "Analyze a meeting transcript chunk. Return JSON only. "
                                "Every decision/commitment/action must cite existing "
                                "evidence_segment_ids from the chunk. Never invent people, "
                                "assignees, deadlines or decisions. Unknown values stay null."
                            ),
                        ),
                        AiMessage(role=AiMessageRole.USER, content="\n".join(lines)[:16000]),
                    ],
                    response_format="json",
                    structured_schema=_LlmAnalysis.model_json_schema(),
                    max_output_tokens=2000,
                    metadata={"provider_key": provider.key},
                )
            )
            raw = response.output_json or json.loads(response.output_text)
            part = _LlmAnalysis.model_validate(raw)
            if not merged.summary:
                merged.summary = part.summary
            merged.decisions.extend(part.decisions)
            merged.commitments.extend(part.commitments)
            merged.actions.extend(part.actions)
            merged.rejected_or_superseded.extend(part.rejected_or_superseded)
            merged.open_questions.extend(part.open_questions)
            merged.risks.extend(part.risks)
        if not merged.summary:
            raise ValueError("LLM analysis returned no summary")
        return merged

    def _evidence_map(self, segments: list[dict]) -> dict[str, dict]:
        return {str(segment.get("id")): segment for segment in segments}

    def _filtered_evidence(self, evidence_ids: list[str], by_id: dict[str, dict]) -> list[dict]:
        return [item for sid in evidence_ids if sid in by_id for item in _evidence(by_id[sid])]

    async def _persist_llm_decisions(
        self, meeting: Meeting, analysis: _LlmAnalysis, segments: list[dict], version: int
    ) -> list:
        by_id = self._evidence_map(segments)
        created = []
        entries = [
            *analysis.decisions,
            *[
                item.model_copy(update={"status": "rejected"})
                for item in analysis.rejected_or_superseded
            ],
        ]
        for entry in entries:
            evidence = self._filtered_evidence(entry.evidence_segment_ids, by_id)
            if not evidence:
                continue
            status = (
                entry.status
                if entry.status
                in {"proposed", "confirmed", "rejected", "superseded", "implemented"}
                else "proposed"
            )
            created.append(
                await self.repo.add_decision(
                    meeting,
                    title=entry.title[:255],
                    rationale=entry.rationale,
                    status=status,
                    analysis_version=version,
                    evidence_json=evidence,
                )
            )
        return created

    async def _persist_llm_actions(
        self, meeting: Meeting, analysis: _LlmAnalysis, segments: list[dict], version: int
    ) -> list:
        by_id = self._evidence_map(segments)
        created = []
        position = 0
        for entry in [*analysis.actions, *analysis.commitments]:
            if entry.type not in {"task.create", "project.create"}:
                continue
            evidence = self._filtered_evidence(entry.evidence_segment_ids, by_id)
            if not evidence:
                continue
            key = hashlib.sha256(
                f"{meeting.id}:{version}:llm:{position}:{entry.title}".encode()
            ).hexdigest()[:32]
            created.append(
                await self.repo.add_action(
                    meeting,
                    action_type=entry.type,
                    title=entry.title[:255],
                    description=entry.description,
                    priority=entry.priority
                    if entry.priority in {"low", "medium", "high"}
                    else "medium",
                    status="proposed",
                    requires_approval=True,
                    analysis_version=version,
                    evidence_json=evidence,
                    idempotency_key=key,
                    position=position,
                )
            )
            position += 1
        return created

    async def _extract_decisions(
        self, meeting: Meeting, segments: list[dict], analysis_version: int
    ) -> list:
        decisions = []
        for segment in segments:
            text = str(segment.get("text") or "")
            if not any(marker in text.lower() for marker in _DECISION_MARKERS):
                continue
            decisions.append(
                await self.repo.add_decision(
                    meeting,
                    title=_decision_title(text),
                    rationale=text,
                    status="proposed",
                    analysis_version=analysis_version,
                    evidence_json=_evidence(segment),
                )
            )
        return decisions

    async def _extract_actions(
        self, meeting: Meeting, segments: list[dict], analysis_version: int
    ) -> list:
        actions = []
        position = 0
        for segment in segments:
            text = str(segment.get("text") or "")
            lowered = text.lower()
            if not any(marker in lowered for marker in _ACTION_MARKERS):
                continue
            key = hashlib.sha256(
                f"{meeting.id}:{analysis_version}:{segment.get('id')}:{position}".encode()
            ).hexdigest()[:32]
            priority = "high" if "urgent" in lowered else "medium"
            actions.append(
                await self.repo.add_action(
                    meeting,
                    action_type="task.create",
                    title=_decision_title(text),
                    description=text,
                    priority=priority,
                    status="proposed",
                    requires_approval=True,
                    analysis_version=analysis_version,
                    evidence_json=_evidence(segment),
                    idempotency_key=key,
                    position=position,
                )
            )
            position += 1
        return actions

    async def approve(
        self,
        meeting_id: str,
        user_id: str,
        action_ids: list[str],
        organization_id: str | None = None,
    ) -> list[ActionProposalResponse]:
        meeting = await self._owned(meeting_id, user_id, organization_id)
        actions = await self.repo.get_actions(meeting.id, action_ids)
        for action in actions:
            if action.status == "proposed":
                action.status = "approved"
        await self.db.commit()
        return [ActionProposalResponse.model_validate(action) for action in actions]

    async def execute(
        self,
        meeting_id: str,
        actor: User,
        action_ids: list[str],
        idempotency_key: str | None = None,
        organization_id: str | None = None,
    ) -> ExecuteActionsResponse:
        del idempotency_key  # per-action idempotency key is authoritative
        meeting = await self._owned(meeting_id, actor.id, organization_id)
        actions = await self.repo.get_actions(meeting.id, action_ids)
        projects = ProjectsService(self.db)
        executed = []
        skipped: list[str] = []
        for action in actions:
            if action.status == "executed":
                skipped.append(action.id)
                continue
            if action.status == "executing":
                raise SpeechError(409, "Action is already executing")
            if action.requires_approval and action.status != "approved":
                raise SpeechError(409, "Action must be approved before execution")
            if not await self.repo.claim_action(meeting.id, action.id):
                await self.db.rollback()
                skipped.append(action.id)
                continue
            workflow_key = f"meeting-action:{action.id}"
            workflow, _approval, execution = await self._start_tool_execution(
                meeting, action, actor, workflow_key
            )
            try:
                reference = await self._execute_one(action, meeting, actor, projects)
            except Exception as exc:
                execution.status = "failed"
                execution.error_message = type(exc).__name__
                workflow.status = "failed"
                workflow.last_error = type(exc).__name__
                await self.repo.finish_action(action.id, status="approved", execution_ref=None)
                await self.db.commit()
                raise
            await self.repo.finish_action(action.id, status="executed", execution_ref=reference)
            execution.status = "completed"
            execution.output_json = {"execution_ref": reference}
            execution.completed_at = datetime.now(UTC)
            workflow.status = "completed"
            workflow.completed_at = datetime.now(UTC)
            executed.append(action)
        await self.db.commit()
        return ExecuteActionsResponse(
            executed=[ActionProposalResponse.model_validate(a) for a in executed],
            skipped=skipped,
        )

    async def _start_tool_execution(
        self,
        meeting: Meeting,
        action: MeetingActionProposal,
        actor: User,
        workflow_key: str,
    ) -> tuple[AiWorkflowRun, AiToolApproval, AiToolExecution]:
        tenant = meeting.organization_id or actor.id
        parameters = {
            "meeting_id": meeting.id,
            "action_id": action.id,
            "action_type": action.action_type,
            "title": action.title,
        }
        parameters_hash = hashlib.sha256(
            json.dumps(parameters, sort_keys=True).encode()
        ).hexdigest()
        workflow = AiWorkflowRun(
            user_id=actor.id,
            tenant_id=tenant,
            status="running",
            current_step=0,
            state_json=parameters,
            checkpoint_json={},
            idempotency_key=workflow_key,
        )
        self.db.add(workflow)
        await self.db.flush()
        approval = AiToolApproval(
            workflow_run_id=workflow.id,
            tool_identifier=f"meeting.{action.action_type}",
            tool_version=1,
            parameters_hash=parameters_hash,
            tenant_id=tenant,
            execution_context_hash=hashlib.sha256(f"{meeting.id}:{action.id}".encode()).hexdigest(),
            status="approved",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
            approved_by_user_id=actor.id,
            decided_at=datetime.now(UTC),
        )
        self.db.add(approval)
        await self.db.flush()
        execution = AiToolExecution(
            workflow_run_id=workflow.id,
            tool_identifier=f"meeting.{action.action_type}",
            tool_version=1,
            input_hash=parameters_hash,
            idempotency_key=workflow_key,
            side_effect="write",
            approval_id=approval.id,
            status="running",
            attempts=1,
            input_json=parameters,
        )
        self.db.add(execution)
        await self.db.flush()
        return workflow, approval, execution

    async def _execute_one(
        self,
        action: MeetingActionProposal,
        meeting: Meeting,
        actor: User,
        projects: ProjectsService,
    ) -> str:
        if action.action_type == "project.create":
            project = await projects.create_project(
                actor.id, action.title, action.description, commit=False
            )
            return project.id
        if action.action_type == "task.create":
            if not meeting.project_id:
                raise SpeechError(
                    409, "Assign the meeting to a project before executing task actions"
                )
            task, _ = await projects.create_task(
                actor.id,
                actor,
                meeting.project_id,
                ProjectTaskCreate(
                    title=action.title[:255],
                    description=(action.description or "")[:5000] or None,
                    priority=cast(TaskPriority, action.priority),
                    due_date=action.due_date,
                    assignee_id=action.assignee_id,
                ),
                commit=False,
            )
            return task.id
        raise SpeechError(422, "Unsupported action type")

    async def ask(
        self,
        meeting_id: str,
        user_id: str,
        question: str,
        organization_id: str | None = None,
    ) -> AskMeetingResponse:
        transcript = await self.transcript(meeting_id, user_id, organization_id)
        terms = {
            term
            for term in re.findall(r"[a-z0-9]+", question.lower())
            if len(term) >= _MIN_QUERY_TERM_CHARS
        }
        scored = []
        for segment in transcript["segments"]:
            text = str(segment.get("text") or "")
            overlap = sum(1 for term in terms if term in text.lower())
            if overlap:
                scored.append((overlap, segment))
        scored.sort(key=lambda item: item[0], reverse=True)
        if not scored:
            return AskMeetingResponse(answer="No relevant transcript segment was found.")
        answer = " ".join(str(segment.get("text")) for _, segment in scored[:3])
        citations = [
            {
                "segment_id": segment.get("id"),
                "start_ms": segment.get("start_ms"),
                "text": segment.get("text"),
            }
            for _, segment in scored[:3]
        ]
        return AskMeetingResponse(answer=answer, citations=citations)

    async def _owned(
        self, meeting_id: str, user_id: str, organization_id: str | None = None
    ) -> Meeting:
        meeting = await self.repo.get(meeting_id, user_id, organization_id=organization_id)
        if meeting is None:
            raise SpeechError(404, "Meeting not found")
        return meeting
