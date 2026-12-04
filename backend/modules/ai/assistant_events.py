"""Sanitized assistant progress events shared by runtime and SSE transport."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AssistantProgressType = Literal[
    "tool.started",
    "tool.pending_approval",
    "tool.completed",
    "tool.failed",
    "sources.updated",
    "approval.required",
    "external.degraded",
]


class AssistantProgressEvent(BaseModel):
    """Progress metadata safe to display and stream.

    Never include private reasoning, raw tool arguments, credentials or
    unrestricted tool output here. Sources must already be normalized citation
    dictionaries.
    """

    type: AssistantProgressType
    run_id: str
    sequence: int = 0
    tool_identifier: str | None = None
    tool_call_id: str | None = None
    attempt: int = 1
    message: str | None = None
    sources: list[dict] = Field(default_factory=list)
    retrieval_degraded: bool = False
    no_matches: bool = False


_MAX_SNIPPET_CHARS = 240

_ALLOWED_SOURCE_KEYS = {
    "id",
    "title",
    "snippet",
    "sourceType",
    "documentId",
    "recordingId",
    "meetingId",
    "pageNumber",
    "indexRevisionId",
    "transcriptId",
    "transcriptVersion",
    "segmentId",
    "startMs",
    "endMs",
    "url",
}


def sanitize_sources(raw: object, *, limit: int = 20) -> list[dict]:
    """Bound and whitelist citation metadata originating from tool output."""

    if not isinstance(raw, list):
        return []
    sources: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        source = {
            key: value
            for key, value in item.items()
            if key in _ALLOWED_SOURCE_KEYS and isinstance(value, (str, int, float, type(None)))
        }
        identifier = source.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            continue
        title = source.get("title")
        if not isinstance(title, str) or not title:
            continue
        snippet = source.get("snippet")
        if isinstance(snippet, str) and len(snippet) > _MAX_SNIPPET_CHARS:
            source["snippet"] = snippet[:_MAX_SNIPPET_CHARS]
        seen.add(identifier)
        sources.append(source)
        if len(sources) >= limit:
            break
    return sources
