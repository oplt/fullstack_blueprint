from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from backend.core.schemas import RequestModel
from backend.modules.memory.domain import (
    MemoryLevel,
    MemoryPrivacy,
    MemoryScoreKind,
    MemoryStatus,
    MemoryType,
)


class MemoryMetadataResponse(BaseModel):
    memory_level: MemoryLevel
    memory_type: MemoryType
    user_id: str
    agent_id: str
    run_id: str | None = None
    project_id: str | None = None
    source: str
    source_ref: str | None = None
    confidence: float = 0.0
    importance: float = 0.5
    entities: list[str] = Field(default_factory=list)
    privacy: MemoryPrivacy = MemoryPrivacy.NORMAL
    scope: str | None = None
    expires_at: datetime | None = None
    valid_from: datetime | None = None
    consent_status: str | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)
    version: int = 1
    created_at: datetime | None = None
    last_seen_at: datetime | None = None
    last_confirmed_at: datetime | None = None
    occurred_at: datetime | None = None


class MemoryItemResponse(BaseModel):
    id: str
    content: str
    metadata: MemoryMetadataResponse
    score: float | None = None
    score_kind: MemoryScoreKind = "opaque"
    ranking_score: float | None = None
    relevance_score: float = 0
    fusion_score: float = 0
    channel_ranks: dict[str, int] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    registry_id: str | None = None
    status: MemoryStatus = MemoryStatus.ACTIVE
    content_available: bool = True
    superseded_by: str | None = None
    review_expires_at: datetime | None = None


class MemoryVersionResponse(BaseModel):
    memory: MemoryItemResponse
    previous_registry_id: str | None = None
    operation: Literal["add", "update"]
    actor_user_id: str | None = None
    reason: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    changed_at: datetime | None = None


class MemoryWriteRequest(RequestModel):
    content: str = Field(min_length=3, max_length=4000)
    memory_level: MemoryLevel
    memory_type: MemoryType | None = None
    agent_id: str = Field(default="default", min_length=1, max_length=128)
    run_id: str | None = None
    project_id: str | None = None
    source: Literal["manual"] = "manual"
    source_ref: None = None
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    privacy: MemoryPrivacy = MemoryPrivacy.NORMAL
    consent_status: str = Field(default="implicit", pattern="^(implicit|explicit|withdrawn)$")
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=0)
    valid_from: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    occurred_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _validity_order(self):
        if self.valid_from and self.expires_at and self.valid_from >= self.expires_at:
            raise ValueError("valid_from must precede expires_at")
        return self


class MemoryWriteResponse(BaseModel):
    memory_id: str
    memory_level: MemoryLevel
    memory_type: MemoryType
    accepted: bool
    rejection_reason: str | None = None
    status: MemoryStatus = MemoryStatus.ACTIVE
    registry_id: str | None = None


class MemoryConfirmationRequest(RequestModel):
    consent_status: Literal["explicit"]


class MemorySearchRequestBody(RequestModel):
    query: str = Field(min_length=1, max_length=2000)
    agent_id: str = Field(default="default", min_length=1, max_length=128)
    run_id: str | None = None
    project_id: str | None = None
    memory_levels: list[MemoryLevel] | None = Field(default=None, max_length=5)
    limit: int = Field(default=10, ge=1, le=50)

    @model_validator(mode="after")
    def _required_scopes(self):
        if self.memory_levels and MemoryLevel.SESSION in self.memory_levels and not self.run_id:
            raise ValueError("run_id is required for session search")
        if self.memory_levels and MemoryLevel.PROJECT in self.memory_levels and not self.project_id:
            raise ValueError("project_id is required for project search")
        return self


class MemoryForgetRequest(RequestModel):
    reason: str = Field(min_length=3, max_length=500)


class MemoryDeleteAllRequest(RequestModel):
    reason: str = Field(default="user_deleted_all", min_length=3, max_length=500)


class MemoryDeleteAllResponse(BaseModel):
    deleted: int


class MemoryCorrectionRequest(RequestModel):
    content: str = Field(min_length=3, max_length=4000)
    reason: str = Field(min_length=3, max_length=500)


class MemoryAuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str | None
    agent_id: str | None
    run_id: str | None
    project_id: str | None
    operation: str
    external_memory_id: str | None
    memory_level: str | None
    memory_type: str | None
    source_ref: str | None
    created_at: datetime
