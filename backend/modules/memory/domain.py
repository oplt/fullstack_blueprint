from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MemoryScoreKind = Literal[
    "similarity", "relevance", "cosine_similarity", "cosine_distance", "opaque"
]


class PermanentExtractionError(RuntimeError):
    """Extraction failed and repeating the same delivery cannot resolve it."""


class MemoryLevel(StrEnum):
    SESSION = "session"
    USER = "user"
    AGENT = "agent"
    PROJECT = "project"
    EPISODIC = "episodic"


class MemoryType(StrEnum):
    # Durable semantic categories (application-owned extraction taxonomy).
    SEMANTIC = "semantic"
    EPISODIC = "episodic"
    PROCEDURAL = "procedural"
    PREFERENCE = "preference"
    DECISION = "decision"
    PROJECT = "project"

    # Legacy/compatibility categories retained for existing stored metadata.
    FACT = "fact"
    GOAL = "goal"
    SKILL_LEVEL = "skill_level"
    INSTRUCTION = "instruction"
    WARNING = "warning"
    TASK_STATE = "task_state"
    PROJECT_CONTEXT = "project_context"
    EVENT = "event"


class MemoryStatus(StrEnum):
    CANDIDATE = "candidate"
    PENDING_CONFIRMATION = "pending_confirmation"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    ARCHIVED = "archived"
    EXPIRED = "expired"
    DELETED = "deleted"
    QUARANTINED = "quarantined"
    REJECTED = "rejected"
    CONFIRMING = "confirming"
    APPROVAL_UNCERTAIN = "approval_uncertain"
    DELETE_PENDING = "delete_pending"
    CORRECTED = "corrected"


EXPIRABLE_STATUSES = ("active", "pending_confirmation", "corrected", "superseded")


class ConsolidationOperation(StrEnum):
    ADD = "add"
    UPDATE = "update"
    MERGE = "merge"
    SUPERSEDE = "supersede"
    DELETE = "delete"
    NONE = "none"


# The LLM may propose a memory type but must never propose its own scope, owner
# or permissions. This mapping is the only authoritative type -> level routing.
_TYPE_LEVEL: dict[MemoryType, MemoryLevel] = {
    MemoryType.PREFERENCE: MemoryLevel.USER,
    MemoryType.SEMANTIC: MemoryLevel.USER,
    MemoryType.FACT: MemoryLevel.USER,
    MemoryType.GOAL: MemoryLevel.USER,
    MemoryType.SKILL_LEVEL: MemoryLevel.USER,
    MemoryType.WARNING: MemoryLevel.USER,
    MemoryType.PROCEDURAL: MemoryLevel.AGENT,
    MemoryType.INSTRUCTION: MemoryLevel.AGENT,
    MemoryType.DECISION: MemoryLevel.PROJECT,
    MemoryType.PROJECT: MemoryLevel.PROJECT,
    MemoryType.PROJECT_CONTEXT: MemoryLevel.PROJECT,
    MemoryType.EPISODIC: MemoryLevel.EPISODIC,
    MemoryType.EVENT: MemoryLevel.EPISODIC,
    MemoryType.TASK_STATE: MemoryLevel.SESSION,
}


def default_level_for_type(memory_type: MemoryType) -> MemoryLevel:
    """Resolve the durable memory layer from an application-owned category."""

    return _TYPE_LEVEL.get(memory_type, MemoryLevel.USER)


_STRICT_SCOPE_TYPES = frozenset(
    {
        MemoryType.EVENT,
        MemoryType.TASK_STATE,
        MemoryType.DECISION,
        MemoryType.PROJECT,
        MemoryType.PROJECT_CONTEXT,
    }
)


def type_allows_level(memory_type: MemoryType, level: MemoryLevel) -> bool:
    """Keep legacy flexible types, including user episodic, while enforcing intrinsic scope."""
    return memory_type not in _STRICT_SCOPE_TYPES or level == default_level_for_type(memory_type)


class MemorySource(StrEnum):
    CHAT = "chat"
    DOCUMENT = "document"
    FILE = "file"
    TOOL = "tool"
    MANUAL = "manual"
    SYSTEM = "system"
    REPO = "repo"
    API = "api"
    MEETING = "meeting"
    MESSAGING = "messaging"
    MCP = "mcp"
    AGENT = "agent"
    LEGACY = "legacy"


class MemoryPrivacy(StrEnum):
    NORMAL = "normal"
    SENSITIVE = "sensitive"
    DO_NOT_STORE = "do_not_store"


class MemoryOperation(StrEnum):
    ADD = "add"
    SEARCH = "search"
    UPDATE = "update"
    DELETE = "delete"
    FORGET = "forget"
    CONFIRM = "confirm"
    REJECT = "reject"


class AgentScope(StrEnum):
    GLOBAL_AGENT = "global_agent"
    USER_AGENT = "user_agent"


@dataclass(slots=True)
class MemoryMetadata:
    memory_level: MemoryLevel
    memory_type: MemoryType
    user_id: str
    agent_id: str
    run_id: str | None = None
    project_id: str | None = None
    source: MemorySource = MemorySource.CHAT
    source_ref: str | None = None
    confidence: float = 0.0
    importance: float = 0.5
    entities: list[str] = field(default_factory=list)
    created_at: datetime | None = None
    last_seen_at: datetime | None = None
    last_confirmed_at: datetime | None = None
    privacy: MemoryPrivacy = MemoryPrivacy.NORMAL
    version: int = 1
    scope: AgentScope | None = None
    event_type: str | None = None
    occurred_at: datetime | None = None
    valid_from: datetime | None = None
    expires_at: datetime | None = None
    consent_status: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:  # noqa: PLR0912 - serializes optional metadata fields
        if self.extra:
            raise ValueError("Arbitrary memory metadata is unsupported")
        payload: dict[str, Any] = {
            "memory_level": self.memory_level.value,
            "memory_type": self.memory_type.value,
            "user_id": self.user_id,
            "agent_id": self.agent_id,
            "source": self.source.value,
            "confidence": self.confidence,
            "importance": self.importance,
            "privacy": self.privacy.value,
            "version": self.version,
        }
        if self.entities:
            payload["entities"] = list(self.entities)
        if self.run_id:
            payload["run_id"] = self.run_id
        if self.project_id:
            payload["project_id"] = self.project_id
        if self.source_ref:
            payload["source_ref"] = self.source_ref
        if self.created_at:
            payload["created_at"] = self.created_at.isoformat()
        if self.last_seen_at:
            payload["last_seen_at"] = self.last_seen_at.isoformat()
        if self.last_confirmed_at:
            payload["last_confirmed_at"] = self.last_confirmed_at.isoformat()
        if self.scope:
            payload["scope"] = self.scope.value
        if self.event_type:
            payload["event_type"] = self.event_type
        if self.occurred_at:
            payload["occurred_at"] = self.occurred_at.isoformat()
        if self.valid_from:
            payload["valid_from"] = self.valid_from.isoformat()
        if self.expires_at:
            payload["expires_at"] = self.expires_at.isoformat()
        if self.consent_status:
            payload["consent_status"] = self.consent_status
        if self.provenance:
            payload["provenance"] = dict(self.provenance)
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryMetadata:
        provenance = data.get("provenance")

        def _datetime(value: Any) -> datetime | None:
            if not value:
                return None
            if isinstance(value, datetime):
                return value
            try:
                return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            except ValueError:
                return None

        return cls(
            memory_level=MemoryLevel(data.get("memory_level", MemoryLevel.USER.value)),
            memory_type=MemoryType(data.get("memory_type", MemoryType.FACT.value)),
            user_id=str(data.get("user_id", "")),
            agent_id=str(data.get("agent_id", "")),
            run_id=data.get("run_id"),
            project_id=data.get("project_id"),
            source=MemorySource(data.get("source", MemorySource.CHAT.value)),
            source_ref=data.get("source_ref"),
            confidence=float(data.get("confidence", 0.0)),
            importance=float(data.get("importance", 0.5)),
            entities=[str(value) for value in (data.get("entities") or []) if value],
            privacy=MemoryPrivacy(data.get("privacy", MemoryPrivacy.NORMAL.value)),
            version=int(data.get("version", 1)),
            scope=AgentScope(data["scope"]) if data.get("scope") else None,
            event_type=data.get("event_type"),
            created_at=_datetime(data.get("created_at")),
            last_seen_at=_datetime(data.get("last_seen_at")),
            last_confirmed_at=_datetime(data.get("last_confirmed_at")),
            occurred_at=_datetime(data.get("occurred_at")),
            valid_from=_datetime(data.get("valid_from")),
            expires_at=_datetime(data.get("expires_at")),
            consent_status=data.get("consent_status"),
            provenance=provenance if isinstance(provenance, dict) else {},
        )


@dataclass(slots=True)
class MemoryItem:
    id: str
    content: str
    metadata: MemoryMetadata
    score: float | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    score_kind: MemoryScoreKind = "similarity"
    channel_ranks: dict[str, int] = field(default_factory=dict)
    fusion_score: float = 0.0
    relevance_score: float = 0.0
    ranking_score: float | None = None
    registry_id: str | None = None
    status: str = "active"
    content_available: bool = True
    superseded_by: str | None = None
    review_expires_at: datetime | None = None


class MemorySearchStatus(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"


@dataclass(slots=True)
class MemorySearchOutcome:
    items: list[MemoryItem]
    status: MemorySearchStatus


@dataclass(slots=True)
class MemoryWriteResult:
    memory_id: str
    memory_level: MemoryLevel
    memory_type: MemoryType
    accepted: bool
    rejection_reason: str | None = None
    status: str = "active"
    registry_id: str | None = None


@dataclass(slots=True)
class MemorySearchRequest:
    user_id: str
    agent_id: str
    query: str
    run_id: str | None = None
    project_id: str | None = None
    memory_levels: list[MemoryLevel] | None = None
    limit: int = 10


@dataclass(slots=True)
class WorkingMemoryContext:
    """Ephemeral per-request context — never persisted."""

    user_message: str
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    reasoning_inputs: list[str] = field(default_factory=list)
    retrieved_memories: list[MemoryItem] = field(default_factory=list)
    run_id: str | None = None
    project_id: str | None = None


class MemoryCandidate(BaseModel):
    """Validated, server-neutral memory candidate produced by extraction.

    Tenant, user, agent, project and permission identifiers are intentionally
    absent: they are always resolved server-side from authenticated context.
    LLM confidence/importance values are heuristic signals, not calibrated
    probabilities, and are treated accordingly by policy.
    """

    model_config = ConfigDict(extra="ignore")

    content: str = Field(min_length=3, max_length=2000)
    memory_type: MemoryType = MemoryType.SEMANTIC
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    entities: list[str] = Field(default_factory=list, max_length=32)
    source_message_ids: list[str] = Field(default_factory=list, max_length=32)
    inferred: bool = False
    requires_confirmation: bool = False
    valid_from: datetime | None = None
    expires_at: datetime | None = None
    occurred_at: datetime | None = None
    confidence_rationale: str | None = Field(default=None, max_length=256)
    evidence_quote: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="before")
    @classmethod
    def _reject_server_fields(cls, value: Any) -> Any:
        if isinstance(value, dict) and "last_confirmed_at" in value:
            raise ValueError("last_confirmed_at is server-owned")
        return value

    @field_validator("content")
    @classmethod
    def _normalize_content(cls, value: str) -> str:
        return " ".join(value.strip().split())

    @field_validator("valid_from", "expires_at", "occurred_at")
    @classmethod
    def _require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("Memory timestamps must include a timezone")
        return value.astimezone(UTC) if value is not None else None

    @model_validator(mode="after")
    def _check_validity_order(self) -> MemoryCandidate:
        if self.valid_from and self.expires_at and self.valid_from >= self.expires_at:
            raise ValueError("valid_from must precede expires_at")
        return self

    @field_validator("entities", mode="before")
    @classmethod
    def _normalize_entities(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return []
        cleaned = [" ".join(str(item).strip().split()) for item in value if item]
        return [item for item in cleaned if item][:32]


class MemoryExtractionResult(BaseModel):
    """Structured-output envelope returned by the extraction model."""

    model_config = ConfigDict(extra="ignore")

    memories: list[MemoryCandidate] = Field(default_factory=list, max_length=50)
