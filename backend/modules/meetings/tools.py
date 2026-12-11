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
    offset: int = Field(default=0, ge=0, le=10_000)
    project_id: str | None = Field(default=None, max_length=64)


class MeetingSearchOutput(BaseModel):
    meetings: list[dict] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)
    matched: int = 0
    scanned: int = 0
    offset: int = 0
    has_more: bool = False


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
    sources: list[dict] = Field(default_factory=list)


class MeetingDecisionsOutput(BaseModel):
    decisions: list[DecisionResponse] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)


class MeetingActionsOutput(BaseModel):
    actions: list[ActionProposalResponse] = Field(default_factory=list)
    sources: list[dict] = Field(default_factory=list)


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


def _meeting_source(meeting, *, snippet: str | None = None) -> dict:
    return {
        "id": f"meeting:{meeting.id}",
        "title": meeting.title,
        "snippet": (snippet or meeting.summary or meeting.title)[:240],
        "sourceType": "meeting",
        "meetingId": meeting.id,
        "recordingId": meeting.recording_id,
    }


def _evidence_ids(items) -> list[str]:
    ids: list[str] = []
    for item in items:
        evidence = getattr(item, "evidence_json", None) or []
        for entry in evidence[:20]:
            if isinstance(entry, dict):
                segment_id = entry.get("segment_id")
                if isinstance(segment_id, str) and segment_id:
                    ids.append(segment_id)
    return list(dict.fromkeys(ids))


def _transcript_sources(meeting, transcript: dict | None, segment_ids: list[str]) -> list[dict]:
    if not transcript:
        return []
    segments = {item["id"]: item for item in transcript.get("segments") or []}
    sources: list[dict] = []
    for segment_id in segment_ids[:20]:
        segment = segments.get(segment_id)
        if segment is None:
            continue
        sources.append(
            {
                "id": f"{transcript['transcript_id']}:{segment_id}",
                "title": meeting.title,
                "snippet": str(segment.get("text") or "")[:240],
                "sourceType": "transcript",
                "meetingId": meeting.id,
                "recordingId": transcript.get("recording_id") or meeting.recording_id,
                "transcriptId": transcript["transcript_id"],
                "transcriptVersion": transcript.get("transcript_version"),
                "segmentId": segment_id,
                "startMs": segment.get("start_ms"),
                "endMs": segment.get("end_ms"),
            }
        )
    return sources


async def _meeting_transcript(db, detail, context: ToolExecutionContext) -> dict | None:
    try:
        return await MeetingsService(db).transcript(
            detail.id, context.user_id, context.organization_id
        )
    except Exception:
        # Summary/decision metadata remains usable even before a transcript is
        # ready; sources are simply omitted rather than guessed.
        return None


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
    from backend.modules.ai.providers import AiProviderRegistry  # noqa: PLC0415

    provider = AiProviderRegistry().get(context.provider_key)
    ensure_text_allowed(
        policy,
        provider_key=context.provider_key,
        base_url=getattr(provider, "base_url", None),
    )


async def _meeting_detail(context: ToolExecutionContext, meeting_id: str):
    _require_meetings()
    async with SessionLocal() as db:
        try:
            detail = await MeetingsService(db).get(
                meeting_id, context.user_id, organization_id=context.organization_id
            )
            await _ensure_meeting_egress(db, detail, context)
            transcript = await _meeting_transcript(db, detail, context)
            return detail, transcript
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
                offset=payload.offset,
                organization_id=context.organization_id,
                project_id=payload.project_id,
                statuses=("ready", "completed"),
            )
            permitted = []
            sources = []
            for meeting in meetings:
                try:
                    await _ensure_meeting_egress(db, meeting, context)
                except ToolExecutionDenied:
                    continue
                permitted.append(meeting.model_dump(mode="json"))
                sources.append(_meeting_source(meeting))
        except ToolExecutionDenied:
            raise
        except Exception as exc:
            raise ToolExecutionDenied("Meetings are temporarily unavailable") from exc
    return MeetingSearchOutput(
        meetings=permitted,
        sources=sources[:20],
        matched=len(permitted),
        scanned=len(meetings),
        offset=payload.offset,
        has_more=total > payload.offset + len(meetings),
    )


async def get_meeting_summary(payload: MeetingRefInput, context: ToolExecutionContext):
    detail, transcript = await _meeting_detail(context, payload.meeting_id)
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
        sources=[
            _meeting_source(detail),
            *(
                _transcript_sources(
                    detail,
                    transcript,
                    [transcript["segments"][0]["id"]]
                    if transcript and transcript.get("segments")
                    else [],
                )
            ),
        ],
    )


async def get_meeting_decisions(payload: MeetingRefInput, context: ToolExecutionContext):
    detail, transcript = await _meeting_detail(context, payload.meeting_id)
    decisions = detail.decisions[:_MAX_ITEMS]
    return MeetingDecisionsOutput(
        decisions=[
            DecisionResponse.model_validate(
                {
                    **decision.model_dump(mode="json"),
                    "evidence_json": _bounded_evidence(decision.evidence_json),
                }
            )
            for decision in decisions
        ],
        sources=_transcript_sources(detail, transcript, _evidence_ids(decisions)),
    )


async def get_meeting_actions(payload: MeetingRefInput, context: ToolExecutionContext):
    detail, transcript = await _meeting_detail(context, payload.meeting_id)
    actions = detail.actions[:_MAX_ITEMS]
    return MeetingActionsOutput(
        actions=[
            ActionProposalResponse.model_validate(
                {
                    **action.model_dump(mode="json"),
                    "evidence_json": _bounded_evidence(action.evidence_json),
                }
            )
            for action in actions
        ],
        sources=_transcript_sources(detail, transcript, _evidence_ids(actions)),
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
