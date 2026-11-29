"""Public meeting intelligence schemas."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class MeetingCreate(BaseModel):
    title: str = Field(default="Untitled meeting", max_length=255)
    project_id: str | None = Field(default=None, max_length=128)
    recording_id: str | None = Field(default=None, max_length=64)
    language: str | None = Field(default=None, max_length=16)
    metadata: dict = Field(default_factory=dict)


class ParticipantCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=255)
    speaker_label: str = Field(min_length=1, max_length=64)
    user_id: str | None = Field(default=None, max_length=64)
    role: str = Field(default="attendee", max_length=32)


class ParticipantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    speaker_label: str
    user_id: str | None = None
    role: str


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
    evidence_json: list = Field(default_factory=list)
    execution_ref: str | None = None


class MeetingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str
    project_id: str | None = None
    recording_id: str | None = None
    language: str | None = None
    summary: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    created_at: datetime


class MeetingDetail(MeetingResponse):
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


class ApproveActionsRequest(BaseModel):
    action_ids: list[str] = Field(default_factory=list, max_length=100)


class ExecuteActionsRequest(BaseModel):
    action_ids: list[str] = Field(default_factory=list, max_length=100)
    idempotency_key: str | None = Field(default=None, max_length=128)


class ExecuteActionsResponse(BaseModel):
    executed: list[ActionProposalResponse] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)


class AskMeetingRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class AskMeetingResponse(BaseModel):
    answer: str
    citations: list[dict] = Field(default_factory=list)
