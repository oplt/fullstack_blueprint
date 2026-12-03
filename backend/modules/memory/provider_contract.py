"""Provider-neutral contracts and strict response parsing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import Any, Protocol

from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemoryMetadata, MemoryType


def _coerce_enum(enum_cls, value, default):
    try:
        return enum_cls(value)
    except (TypeError, ValueError):
        return default


def _parse_memory_item(raw: dict[str, Any]) -> MemoryItem | None:
    memory_id = raw.get("id") or raw.get("memory_id")
    content = raw.get("memory") or raw.get("text") or raw.get("content")
    if (
        not isinstance(memory_id, str)
        or not memory_id
        or not isinstance(content, str)
        or not content
    ):
        return None
    metadata_raw = raw.get("metadata") or {}
    if not isinstance(metadata_raw, dict):
        metadata_raw = {}
    try:
        metadata = MemoryMetadata.from_dict(metadata_raw)
    except (ValueError, KeyError, TypeError):
        metadata = MemoryMetadata(
            memory_level=_coerce_enum(
                MemoryLevel,
                metadata_raw.get("memory_level"),
                MemoryLevel.USER,
            ),
            memory_type=_coerce_enum(
                MemoryType,
                metadata_raw.get("memory_type"),
                MemoryType.SEMANTIC,
            ),
            user_id=str(metadata_raw.get("user_id", "")),
            agent_id=str(metadata_raw.get("agent_id", "")),
            run_id=metadata_raw.get("run_id"),
            project_id=metadata_raw.get("project_id"),
        )
    raw_score = raw.get("score")
    try:
        score = (
            float(raw_score) if raw_score is not None and not isinstance(raw_score, bool) else None
        )
        if score is not None and not math.isfinite(score):
            score = None
    except (ValueError, TypeError):
        score = None
    return MemoryItem(
        id=str(memory_id),
        content=str(content),
        metadata=metadata,
        score=score,
        score_kind="opaque",
        created_at=_parse_dt(raw.get("created_at")),
        updated_at=_parse_dt(raw.get("updated_at")),
    )


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


class MemoryAdapter(Protocol):
    capabilities: ProviderCapabilities

    @property
    def available(self) -> bool: ...

    async def add(
        self,
        *,
        content: str,
        filters: dict[str, Any],
        metadata: dict[str, Any],
    ) -> dict[str, Any]: ...

    async def search(
        self,
        *,
        query: str,
        filters: dict[str, Any],
        top_k: int,
    ) -> list[MemoryItem]: ...

    async def get(self, memory_id: str) -> MemoryItem | None: ...

    async def get_all(
        self,
        *,
        filters: dict[str, Any],
        top_k: int,
    ) -> list[MemoryItem]: ...

    async def delete(self, memory_id: str) -> None: ...

    async def aclose(self) -> None: ...


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    server_pagination: bool
    bounded_relevance: bool
    inference_disabled: bool = True


class MemoryProviderUnavailableError(RuntimeError):
    """Safe error data; never retain provider bodies, queries or credentials."""

    def __init__(self, kind: str = "unavailable", *, retryable: bool = False):
        super().__init__(f"Memory provider {kind}")
        self.kind = kind
        self.retryable = retryable


def search_results(result: Any, *, bounded_relevance: bool = False) -> list[MemoryItem]:
    if not isinstance(result, dict) or not isinstance(result.get("results"), list):
        raise MemoryProviderUnavailableError("invalid_response")
    items = [
        item
        for row in result["results"]
        if isinstance(row, dict) and (item := _parse_memory_item(row))
    ]
    if bounded_relevance:
        for item in items:
            if item.score is not None and not 0 <= item.score <= 1:
                item.score = None
            item.score_kind = "relevance"
    return items


def write_result(result: Any) -> dict[str, str]:
    if isinstance(result, dict):
        rows = result.get("results", [result])
        if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
            row = rows[0]
            memory_id = row.get("id") or row.get("memory_id")
            if isinstance(memory_id, str) and memory_id and row.get("event", "ADD") == "ADD":
                return {"id": memory_id}
    # A write may have happened even though its acknowledgement is unusable.
    raise MemoryProviderUnavailableError("outcome_unknown")


def classify_error(error: Exception, *, mutation: bool) -> MemoryProviderUnavailableError:
    if isinstance(error, MemoryProviderUnavailableError):
        return error
    status = getattr(getattr(error, "response", None), "status_code", None)
    debug = getattr(error, "debug_info", {})
    status = status or (debug.get("status_code") if isinstance(debug, dict) else None)
    name = type(error).__name__
    if status == HTTPStatus.NOT_FOUND or name == "MemoryNotFoundError":
        kind = "not_found"
    elif status in {401, 403} or name == "AuthenticationError":
        kind = "authentication"
    elif status == HTTPStatus.TOO_MANY_REQUESTS or name == "RateLimitError":
        kind = "rate_limit"
    elif status in {400, 409, 413, 422} or name in {"ValidationError", "ConfigurationError"}:
        kind = "invalid_request"
    elif mutation:
        kind = "outcome_unknown"
    elif (
        isinstance(error, TimeoutError)
        or "Timeout" in name
        or getattr(error, "error_code", "") == "NET_TIMEOUT"
    ):
        kind = "timeout"
    else:
        kind = "unavailable"
    return MemoryProviderUnavailableError(
        kind, retryable=not mutation and kind in {"rate_limit", "timeout", "unavailable"}
    )
