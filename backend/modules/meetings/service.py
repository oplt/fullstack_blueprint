"""Meeting intelligence: analysis, evidence-backed decisions and actions.

Analysis is deterministic by default so it works without an LLM. Proposals are
never executed until explicitly approved, and execution records an idempotency
reference so retries cannot create duplicate tasks or projects.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from backend.modules.ai.speech.provider import SpeechError
from backend.modules.identity.models import User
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
from backend.modules.projects.schemas import ProjectTaskCreate
from backend.modules.projects.service import ProjectsService
from backend.modules.speech.service import SpeechService
from sqlalchemy.ext.asyncio import AsyncSession

_DECISION_MARKERS = ("decide", "decided", "agreed", "we will", "approved", "rejected")
_ACTION_MARKERS = ("need to", "should", "must", "will ", "action item", "todo", "follow up")
_MEETING_PROJECT_NAME = "Meeting follow-ups"
_MIN_QUERY_TERM_CHARS = 3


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


class MeetingsService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = MeetingsRepository(db)

    async def create(
        self, *, user_id: str, organization_id: str | None, payload: MeetingCreate
    ) -> MeetingResponse:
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

    async def get(self, meeting_id: str, user_id: str) -> MeetingDetail:
        meeting = await self._owned(meeting_id, user_id)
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
        self, user_id: str, *, limit: int, offset: int, status: str | None = None
    ) -> tuple[list[MeetingResponse], int]:
        meetings, total = await self.repo.list(user_id, limit=limit, offset=offset, status=status)
        return [MeetingResponse.model_validate(m) for m in meetings], total

    async def start(self, meeting_id: str, user_id: str) -> MeetingResponse:
        meeting = await self._owned(meeting_id, user_id)
        meeting.status = "recording"
        meeting.started_at = datetime.now(UTC)
        await self.db.commit()
        return MeetingResponse.model_validate(meeting)

    async def stop(self, meeting_id: str, user_id: str) -> MeetingResponse:
        meeting = await self._owned(meeting_id, user_id)
        meeting.status = "completed"
        meeting.ended_at = datetime.now(UTC)
        await self.db.commit()
        return MeetingResponse.model_validate(meeting)

    async def add_participant(
        self, meeting_id: str, user_id: str, payload: ParticipantCreate
    ) -> ParticipantResponse:
        meeting = await self._owned(meeting_id, user_id)
        participant = await self.repo.add_participant(
            meeting,
            display_name=payload.display_name,
            speaker_label=payload.speaker_label,
            user_id=payload.user_id,
            role=payload.role,
        )
        await self.db.commit()
        return ParticipantResponse.model_validate(participant)

    async def transcript(self, meeting_id: str, user_id: str) -> dict:
        meeting = await self._owned(meeting_id, user_id)
        if not meeting.recording_id:
            raise SpeechError(422, "Meeting has no recording")
        detail = await SpeechService(self.db).get_recording(meeting.recording_id, user_id)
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

    async def analyze(self, meeting_id: str, user_id: str) -> AnalyzeResponse:
        meeting = await self._owned(meeting_id, user_id)
        transcript = await self.transcript(meeting_id, user_id)
        segments = transcript["segments"]
        summary = _summary(segments)
        await self.repo.clear_proposals(meeting.id)
        decisions = await self._extract_decisions(meeting, segments)
        actions = await self._extract_actions(meeting, segments)
        meeting.summary = summary
        meeting.status = "completed"
        await self.db.commit()
        return AnalyzeResponse(
            meeting_id=meeting.id,
            summary=summary,
            decisions=[DecisionResponse.model_validate(d) for d in decisions],
            actions=[ActionProposalResponse.model_validate(a) for a in actions],
        )

    async def _extract_decisions(self, meeting: Meeting, segments: list[dict]) -> list:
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
                    evidence_json=_evidence(segment),
                )
            )
        return decisions

    async def _extract_actions(self, meeting: Meeting, segments: list[dict]) -> list:
        actions = []
        position = 0
        for segment in segments:
            text = str(segment.get("text") or "")
            lowered = text.lower()
            if not any(marker in lowered for marker in _ACTION_MARKERS):
                continue
            key = hashlib.sha256(
                f"{meeting.id}:{segment.get('id')}:{position}".encode()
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
                    evidence_json=_evidence(segment),
                    idempotency_key=key,
                    position=position,
                )
            )
            position += 1
        return actions

    async def approve(
        self, meeting_id: str, user_id: str, action_ids: list[str]
    ) -> list[ActionProposalResponse]:
        meeting = await self._owned(meeting_id, user_id)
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
    ) -> ExecuteActionsResponse:
        del idempotency_key  # per-action idempotency_key is authoritative
        meeting = await self._owned(meeting_id, actor.id)
        actions = await self.repo.get_actions(meeting.id, action_ids)
        projects = ProjectsService(self.db)
        executed = []
        skipped: list[str] = []
        for action in actions:
            if action.status == "executed":
                skipped.append(action.id)
                continue
            if action.requires_approval and action.status != "approved":
                raise SpeechError(409, "Action must be approved before execution")
            reference = await self._execute_one(action, meeting, actor, projects)
            action.status = "executed"
            action.execution_ref = reference
            executed.append(action)
        await self.db.commit()
        return ExecuteActionsResponse(
            executed=[ActionProposalResponse.model_validate(a) for a in executed],
            skipped=skipped,
        )

    async def _execute_one(
        self,
        action: MeetingActionProposal,
        meeting: Meeting,
        actor: User,
        projects: ProjectsService,
    ) -> str:
        if action.action_type == "project.create":
            project = await projects.create_project(actor.id, action.title, action.description)
            await self.db.flush()
            return project.id
        if action.action_type == "task.create":
            project_id = meeting.project_id
            if not project_id:
                project_id = await self._ensure_project(meeting, actor, projects)
            task, _ = await projects.create_task(
                actor.id,
                actor,
                project_id,
                ProjectTaskCreate(
                    title=action.title[:255],
                    description=(action.description or "")[:5000] or None,
                    priority=action.priority,
                    due_date=action.due_date,
                    assignee_id=action.assignee_id,
                ),
            )
            return task.id
        raise SpeechError(422, "Unsupported action type")

    async def _ensure_project(
        self, meeting: Meeting, actor: User, projects: ProjectsService
    ) -> str:
        project = await projects.create_project(
            actor.id, _MEETING_PROJECT_NAME, f"Tasks extracted from {meeting.title}"
        )
        meeting.project_id = project.id
        await self.db.flush()
        return project.id

    async def ask(self, meeting_id: str, user_id: str, question: str) -> AskMeetingResponse:
        transcript = await self.transcript(meeting_id, user_id)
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

    async def _owned(self, meeting_id: str, user_id: str) -> Meeting:
        meeting = await self.repo.get(meeting_id, user_id)
        if meeting is None:
            raise SpeechError(404, "Meeting not found")
        return meeting
