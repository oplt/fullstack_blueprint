"""Read-only meeting intelligence tools for the assistant registry."""

from __future__ import annotations

import logging

from backend.core.config import settings
from backend.core.db.session import SessionLocal
from backend.core.processing_policy import ensure_text_allowed, recording_policy, strictest
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.meetings.schemas import ActionProposalResponse, DecisionResponse
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech.repository import SpeechRepository
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

_MAX_ITEMS = 50


class MeetingSearchInput(BaseModel):
    query: str = Field(default="", max_length=200)
    limit: int = Field(default=10, ge=1, le=20)


class MeetingSearchOutput(BaseModel):
    meetings: list[dict] = Field(default_factory=list)
    matched: int = 0
    scanned: int = 0


class MeetingRefInput(BaseModel):
    meeting_id: str = Field(min_length=1, max_length=64)


class MeetingSummaryOutput(BaseModel):
    meeting_id: str
    title: str
    status: str
    summary: str | None = None
    project_id: str | None = None
    participants: list[dict] = Field(default_factory=list)
    created_at: str | None = None


class MeetingDecisionsOutput(BaseModel):
    decisions: list[DecisionResponse] = Field(default_factory=list)


class MeetingActionsOutput(BaseModel):
    actions: list[ActionProposalResponse] = Field(default_factory=list)


def _require_meetings() -> None:
    if not settings.MEETINGS_ENABLED:
        raise ToolExecutionDenied("Meeting intelligence is disabled")


_EVIDENCE_KEYS = {"segment_id", "speaker", "start_ms", "end_ms", "text"}


def _bounded_evidence(evidence: object) -> list[dict]:
    if not isinstance(evidence, list):
        return []
    bounded: list[dict] = []
    for item in evidence[:20]:
        if not isinstance(item, dict):
            continue
        entry = {key: item[key] for key in _EVIDENCE_KEYS if key in item}
        text = entry.get("text")
        if isinstance(text, str):
            entry["text"] = text[:500]
        bounded.append(entry)
    return bounded


async def _ensure_meeting_egress(db, detail, context: ToolExecutionContext) -> None:
    if context.provider_key is None:
        raise ToolExecutionDenied("Meeting processing provider is required")
    policy = await resolve_for_organization(db, context.organization_id)
    if detail.recording_id:
        recording = await SpeechRepository(db).get_recording(
            detail.recording_id,
            context.user_id,
            organization_id=context.organization_id,
        )
        if recording is not None:
            policy = strictest(policy, recording_policy(recording))
    ensure_text_allowed(policy, provider_key=context.provider_key)


async def _meeting_detail(context: ToolExecutionContext, meeting_id: str):
    _require_meetings()
    async with SessionLocal() as db:
        try:
            detail = await MeetingsService(db).get(
                meeting_id, context.user_id, organization_id=context.organization_id
            )
            await _ensure_meeting_egress(db, detail, context)
            return detail
        except ToolExecutionDenied:
            raise
        except Exception as exc:  # domain errors are deliberately not leaked
            raise ToolExecutionDenied("Meeting not found or inaccessible") from exc


async def search_meetings(payload: MeetingSearchInput, context: ToolExecutionContext):
    _require_meetings()
    async with SessionLocal() as db:
        try:
            meetings, total = await MeetingsService(db).search(
                context.user_id,
                query=payload.query,
                limit=min(payload.limit, _MAX_ITEMS),
                offset=0,
                organization_id=context.organization_id,
                statuses=("ready", "completed"),
            )
            permitted = []
            for meeting in meetings:
                try:
                    await _ensure_meeting_egress(db, meeting, context)
                except ToolExecutionDenied:
                    continue
                permitted.append(meeting.model_dump(mode="json"))
        except ToolExecutionDenied:
            raise
        except Exception as exc:
            raise ToolExecutionDenied("Meetings are temporarily unavailable") from exc
    return MeetingSearchOutput(
        meetings=permitted,
        matched=total,
        scanned=len(meetings),
    )


async def get_meeting_summary(payload: MeetingRefInput, context: ToolExecutionContext):
    detail = await _meeting_detail(context, payload.meeting_id)
    return MeetingSummaryOutput(
        meeting_id=detail.id,
        title=detail.title,
        status=detail.status,
        summary=detail.summary,
        project_id=detail.project_id,
        participants=[
            {
                "display_name": participant.display_name,
                "speaker_label": participant.speaker_label,
                "role": participant.role,
            }
            for participant in detail.participants[:20]
        ],
        created_at=detail.created_at.isoformat() if detail.created_at else None,
    )


async def get_meeting_decisions(payload: MeetingRefInput, context: ToolExecutionContext):
    detail = await _meeting_detail(context, payload.meeting_id)
    return MeetingDecisionsOutput(
        decisions=[
            {
                **decision.model_dump(mode="json"),
                "evidence_json": _bounded_evidence(decision.evidence_json),
            }
            for decision in detail.decisions[:_MAX_ITEMS]
        ]
    )


async def get_meeting_actions(payload: MeetingRefInput, context: ToolExecutionContext):
    detail = await _meeting_detail(context, payload.meeting_id)
    return MeetingActionsOutput(
        actions=[
            {
                **action.model_dump(mode="json"),
                "evidence_json": _bounded_evidence(action.evidence_json),
            }
            for action in detail.actions[:_MAX_ITEMS]
        ]
    )


def register_meeting_tools(registry: TypedToolRegistry) -> None:
    if not settings.MEETINGS_ENABLED:
        return
    read = frozenset({"ai.tool.read"})
    registry.register(
        ToolDefinition(
            identifier="meetings.search",
            description=(
                "Search authorized meetings by title or summary; an empty query "
                "returns recent meetings. Returns bounded meeting metadata."
            ),
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=MeetingSearchInput,
        output_model=MeetingSearchOutput,
        handler=search_meetings,
    )
    registry.register(
        ToolDefinition(
            identifier="meetings.get_summary",
            description=(
                "Retrieve the authorized summary and participants of a finalized meeting."
            ),
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=MeetingRefInput,
        output_model=MeetingSummaryOutput,
        handler=get_meeting_summary,
    )
    registry.register(
        ToolDefinition(
            identifier="meetings.get_decisions",
            description=(
                "Retrieve authorized meeting decisions with their status and transcript evidence."
            ),
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=MeetingRefInput,
        output_model=MeetingDecisionsOutput,
        handler=get_meeting_decisions,
    )
    registry.register(
        ToolDefinition(
            identifier="meetings.get_actions",
            description="Retrieve authorized meeting action proposals and their status.",
            required_permissions=read,
            side_effect=ToolSideEffect.READ_ONLY,
        ),
        input_model=MeetingRefInput,
        output_model=MeetingActionsOutput,
        handler=get_meeting_actions,
    )
