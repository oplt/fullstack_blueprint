"""Authorized memory context retrieval and ranking.

Retrieval reuses the provider search surface and adds application-owned ranking:
temporal validity filtering, exact/duplicate collapse, hybrid relevance fusion
and a bounded context-token budget. Retrieved memories are always presented as
untrusted background data, never as executable instructions.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC
from typing import Protocol

from backend.core.prompt_context import render_reference_data
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemorySearchRequest
from backend.modules.memory.provider import MEMORY_CONTEXT_HEADER
from backend.modules.memory.telemetry import (
    memory_context_truncated,
    memory_retrieval_ranked,
    retrieved_memory_count,
)

RETRIEVAL_ORDER: tuple[MemoryLevel, ...] = (
    MemoryLevel.USER,
    MemoryLevel.PROJECT,
    MemoryLevel.SESSION,
    MemoryLevel.AGENT,
    MemoryLevel.EPISODIC,
)

PROMPT_MIN_RELEVANCE = 0.15
PROMPT_OVERFETCH_MULTIPLIER = 3
PROMPT_OVERFETCH_MAX = 50
_TYPE_LABELS: dict[str, str] = {
    "preference": "preference",
    "decision": "decision",
    "project": "project",
    "procedural": "procedure",
    "instruction": "agent rule",
    "episodic": "event",
    "event": "event",
    "fact": "fact",
    "semantic": "fact",
}


@dataclass(frozen=True, slots=True)
class ContextBlock:
    text: str
    included_ids: tuple[str, ...]
    tokens_used: int
    dropped_count: int


def _safe_text(value: str) -> str:
    return " ".join(
        "".join(
            " " if char.isspace() else "" if unicodedata.category(char).startswith("C") else char
            for char in value
        ).split()
    )


def included_memory_items(items: list[MemoryItem], ids: tuple[str, ...]) -> list[MemoryItem]:
    wanted = set(ids)
    selected: list[MemoryItem] = []
    for item in items:
        reference_id = item.registry_id
        if reference_id is not None and reference_id in wanted:
            selected.append(item)
            wanted.remove(reference_id)
    return selected


class MemoryContextBuilder:
    def __init__(
        self,
        memory_service: MemoryServiceProtocol,
        *,
        config: MemoryConfig | None = None,
    ):
        self.memory_service = memory_service
        self.config = config or MemoryConfig.from_settings()

    async def build_context_block(self, request: MemorySearchRequest) -> str:
        items = await self.recall_ranked(request)
        return self.format_context_block(items)

    def format_context_block(
        self, items: list[MemoryItem], *, token_budget: int | None = None
    ) -> str:
        return self.select_context_block(items, token_budget=token_budget).text

    def select_context_block(
        self,
        items: list[MemoryItem],
        *,
        token_budget: int | None = None,
        token_counter: Callable[[str], int] | None = None,
    ) -> ContextBlock:
        retrieved_memory_count.inc(len(items))
        if not items:
            return ContextBlock("", (), 0, 0)

        # UTF-8 bytes are a conservative upper bound when the generation model's
        # tokenizer is unknown. Count the complete serialized block, including
        # escaped content and wrapper overhead.
        count = token_counter or (lambda value: len(value.encode("utf-8")))
        budget = max(
            0, token_budget if token_budget is not None else self.config.context_token_budget
        )
        entries: list[dict[str, str]] = []
        included: list[str] = []
        seen_ids: set[str] = set()
        block = ""
        for item in items:
            reference_id = item.registry_id
            if not reference_id:
                continue
            if reference_id in seen_ids:
                continue
            seen_ids.add(reference_id)
            memory_type = item.metadata.memory_type.value
            label = _TYPE_LABELS.get(memory_type, memory_type)
            level = item.metadata.memory_level.value
            source = item.metadata.source.value
            temporal = _temporal_label(item)
            entry = {
                "citation": f"memory:{reference_id}",
                "kind": f"{level}/{label}",
                "content": _safe_text(item.content),
                "source": source,
                "temporal": temporal.strip(),
            }
            candidate = MEMORY_CONTEXT_HEADER + render_reference_data(
                "untrusted_memories", [*entries, entry]
            )
            if count(candidate) > budget:
                continue
            entries.append(entry)
            included.append(reference_id)
            block = candidate
        dropped = len(items) - len(included)
        if dropped:
            memory_context_truncated.inc(dropped)
        return ContextBlock(block, tuple(included), count(block) if block else 0, dropped)

    async def recall_ranked(
        self, request: MemorySearchRequest, *, audit_commit: bool = True
    ) -> list[MemoryItem]:
        if request.memory_levels is None:
            # Prompt composition may have no authorized run or project yet.
            # Those scopes are valid only when explicitly supplied with their
            # corresponding ownership context; implicit recall stays global.
            levels = [
                level
                for level in RETRIEVAL_ORDER
                if level not in {MemoryLevel.SESSION, MemoryLevel.PROJECT}
                or (level == MemoryLevel.SESSION and request.run_id)
                or (level == MemoryLevel.PROJECT and request.project_id)
            ]
        else:
            levels = request.memory_levels
        ordered_levels = [level for level in RETRIEVAL_ORDER if level in levels]
        if not ordered_levels:
            return []

        limit = min(request.limit or self.config.top_k, self.config.top_k)
        overfetch = min(
            max(limit * PROMPT_OVERFETCH_MULTIPLIER, limit),
            PROMPT_OVERFETCH_MAX,
        )
        search_request = replace(request, memory_levels=ordered_levels, limit=overfetch)
        collected = await self.memory_service.recall(search_request, audit_commit=audit_commit)
        if not collected:
            return []

        # Apply the relevance floor before final truncation so irrelevant
        # high-prior rows cannot crowd out true prompt hits.
        ranked = [item for item in collected if item.relevance_score >= PROMPT_MIN_RELEVANCE]
        memory_retrieval_ranked.inc(len(ranked))
        return ranked[:limit]


def _temporal_label(item: MemoryItem) -> str:
    if item.metadata.expires_at is not None:
        return f" expires={item.metadata.expires_at.date().isoformat()}"
    occurred = item.metadata.occurred_at
    if occurred is not None:
        normalized = occurred if occurred.tzinfo else occurred.replace(tzinfo=UTC)
        return f" occurred={normalized.date().isoformat()}"
    return ""


class MemoryServiceProtocol(Protocol):
    async def recall(
        self,
        request: MemorySearchRequest,
        *,
        audit_commit: bool = True,
    ) -> list[MemoryItem]: ...


__all__ = [
    "RETRIEVAL_ORDER",
    "MemoryContextBuilder",
    "MemoryServiceProtocol",
]
