"""Public meeting intelligence schemas."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.modules.speech.schemas import TranscriptSegmentEdit
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator


class MeetingCreate(BaseModel):
    title: str = Field(default="Untitled meeting", max_length=255)
    project_id: str | None = Field(default=None, max_length=128)
    recording_id: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    timezone: str | None = Field(default=None, max_length=64)
    metadata: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_timezone(self):
        if self.timezone:
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("timezone must be a valid IANA timezone") from None
        return self


class MeetingStartRequest(BaseModel):
    consent_acknowledged: bool = False


class MeetingAbortRequest(BaseModel):
    delete_audio: bool = False


class ParticipantCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=255)
    speaker_label: str = Field(min_length=1, max_length=64)
    user_id: str | None = Field(default=None, max_length=64)
    role: str = Field(default="attendee", max_length=32)
    identity_verified: bool = False


class ParticipantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    speaker_label: str
    user_id: str | None = None
    role: str
    identity_verified: bool = False
    mapping_source: str | None = None


class DecisionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    rationale: str | None = None
    status: str
    analysis_version: int = 0
    evidence_json: list = Field(default_factory=list)
    created_at: datetime


class ActionProposalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    action_type: str
    title: str
    description: str | None = None
    assignee_id: str | None = None
    priority: str
    due_date: date | None = None
    status: str
    requires_approval: bool
    analysis_version: int = 0
    revision: int = 1
    resolution_status: str = "pending"
    parameters_json: dict = Field(default_factory=dict)
    parameters_hash: str | None = None
    evidence_json: list = Field(default_factory=list)
    transcript_version: int = 0
    approved_at: datetime | None = None
    execution_ref: str | None = None


class MeetingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str
    project_id: str | None = None
    recording_id: str | None = None
    language: str | None = None
    timezone: str | None = None
    summary: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime


class MeetingProcessingStatus(BaseModel):
    stage: Literal[
        "scheduled",
        "recording",
        "queued",
        "transcribing",
        "transcript_ready",
        "analyzing",
        "completed",
        "failed",
        "no_speech",
        "cancelled",
    ]
    speech_job_id: str | None = None
    analysis_run_id: str | None = None
    retryable: bool = False
    error_code: str | None = None
    transcript_available: bool = False
    transcript_version: int = 0
    analysis_expected: bool = False


class MeetingDetail(MeetingResponse):
    processing: MeetingProcessingStatus
    topics: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    unresolved_commitments: list[dict] = Field(default_factory=list)
    participants: list[ParticipantResponse] = Field(default_factory=list)
    decisions: list[DecisionResponse] = Field(default_factory=list)
    actions: list[ActionProposalResponse] = Field(default_factory=list)


class MeetingListResponse(BaseModel):
    items: list[MeetingResponse]
    total: int


class AnalyzeResponse(BaseModel):
    meeting_id: str
    summary: str
    decisions: list[DecisionResponse] = Field(default_factory=list)
    actions: list[ActionProposalResponse] = Field(default_factory=list)
    commitments: list[ActionProposalResponse] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    analysis_run_id: str | None = None
    analysis_status: str | None = None


class MeetingAnalysisRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    meeting_id: str
    status: str
    stage: str
    completed_chunks: int
    total_chunks: int
    attempts: int = 0
    transcript_version: int = 0
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class ApproveActionsRequest(BaseModel):
    action_ids: list[str] = Field(default_factory=list, max_length=100)
    expected_revisions: dict[str, PositiveInt] | None = Field(default=None, max_length=100)


class MeetingActionUpdate(BaseModel):
    project_id: str | None = Field(default=None, max_length=128)
    reviewed: bool = False
    expected_revision: PositiveInt
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    assignee_id: str | None = Field(default=None, max_length=64)
    due_date: date | None = None
    priority: str | None = Field(default=None, pattern=r"^(low|medium|high)$")

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> MeetingActionUpdate:
        for field in ("title", "priority"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ExecuteActionsRequest(BaseModel):
    action_ids: list[str] = Field(default_factory=list, max_length=100)
    idempotency_key: str | None = Field(default=None, max_length=128)
    expected_revisions: dict[str, PositiveInt] | None = Field(default=None, max_length=100)


class MeetingActionOutcome(BaseModel):
    action_id: str
    status: Literal[
        "executed",
        "already_executed",
        "running",
        "failed",
        "unknown",
        "requires_review",
    ]
    error_code: str | None = None
    execution_ref: str | None = None
    retryable: bool = False


class ExecuteActionsResponse(BaseModel):
    executed: list[ActionProposalResponse] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    outcomes: list[MeetingActionOutcome] = Field(default_factory=list)


class MeetingTranscriptPatch(BaseModel):
    expected_transcript_version: PositiveInt
    text: str | None = Field(default=None, min_length=0, max_length=200_000)
    segments: list[TranscriptSegmentEdit] = Field(default_factory=list, max_length=10_000)

    @model_validator(mode="after")
    def require_content(self) -> MeetingTranscriptPatch:
        if self.text is None and not self.segments:
            raise ValueError("text or segments are required")
        return self


class AskMeetingRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class AskMeetingResponse(BaseModel):
    answer: str
    mode: Literal["grounded_answer", "excerpts", "no_evidence", "degraded"] = "excerpts"
    citations: list[dict] = Field(default_factory=list)
