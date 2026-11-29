"""Public schemas for voice notes and their transformations."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

NoteCategory = Literal[
    "idea",
    "task",
    "project",
    "bug",
    "reminder",
    "research",
    "journal",
    "meeting",
    "content",
    "prompt",
]


class NoteCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    body: str = Field(default="", max_length=200_000)
    category: NoteCategory | None = None
    recording_id: str | None = Field(default=None, max_length=64)
    transcript_id: str | None = Field(default=None, max_length=64)
    conversation_id: str | None = Field(default=None, max_length=64)
    project_id: str | None = Field(default=None, max_length=128)
    tags: list[str] = Field(default_factory=list, max_length=32)


class NoteUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    body: str | None = Field(default=None, max_length=200_000)
    category: NoteCategory | None = None
    project_id: str | None = Field(default=None, max_length=128)
    tags: list[str] | None = Field(default=None, max_length=32)
    status: Literal["active", "archived"] | None = None


class NoteVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    version: int
    kind: str
    content: str
    created_by_user_id: str | None = None
    created_at: datetime


class NoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    body: str
    summary: str | None = None
    category: str
    tags: list[str] = Field(default_factory=list)
    status: str
    project_id: str | None = None
    recording_id: str | None = None
    transcript_id: str | None = None
    conversation_id: str | None = None
    created_at: datetime
    updated_at: datetime


class NoteDetail(NoteResponse):
    versions: list[NoteVersionResponse] = Field(default_factory=list)


class NoteListResponse(BaseModel):
    items: list[NoteResponse]
    total: int


class NoteTransformRequest(BaseModel):
    style: Literal["organized", "improved", "summary", "outline"] = "organized"
    persist: bool = True


class NoteTransformResponse(BaseModel):
    note_id: str
    version: NoteVersionResponse | None = None
    content: str


class NoteClassifyResponse(BaseModel):
    note_id: str
    category: str
    confidence: float
    tags: list[str] = Field(default_factory=list)


class ProposedAction(BaseModel):
    type: Literal["project.create", "task.create", "note.link"]
    title: str
    description: str | None = None
    priority: Literal["low", "medium", "high"] = "medium"
    requires_approval: bool = True


class NoteActionsResponse(BaseModel):
    note_id: str
    actions: list[ProposedAction] = Field(default_factory=list)


class NoteEnrichmentResponse(BaseModel):
    note_id: str
    source: Literal["llm", "fallback"]
    title: str
    summary: str
    category: str
    tags: list[str] = Field(default_factory=list)
    key_points: list[str] = Field(default_factory=list)
    improved_text: str
    suggested_actions: list[str] = Field(default_factory=list)


class RelatedNoteResponse(BaseModel):
    note_id: str
    title: str
    category: str
    score: float
    shared_tags: list[str] = Field(default_factory=list)
