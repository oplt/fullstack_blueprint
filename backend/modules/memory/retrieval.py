"""Authorized memory context retrieval and ranking.

Retrieval reuses the provider search surface and adds application-owned ranking:
temporal validity filtering, exact/duplicate collapse, hybrid relevance fusion
and a bounded context-token budget. Retrieved memories are always presented as
untrusted background data, never as executable instructions.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC
from typing import Protocol

from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.consolidation import MemoryConsolidator
from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemorySearchRequest
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.provider import MEMORY_CONTEXT_HEADER
from backend.modules.memory.ranking import LEVEL_WEIGHTS, MemoryRanker, memory_recency_weight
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

# Rough token estimate; avoids importing tokenizer infrastructure on the hot path.
_CHARS_PER_TOKEN = 4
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


class MemoryContextBuilder:
    def __init__(
        self,
        memory_service: MemoryServiceProtocol,
        consolidator: MemoryConsolidator | None = None,
        *,
        config: MemoryConfig | None = None,
        ranker: MemoryRanker | None = None,
    ):
        self.memory_service = memory_service
        self.config = config or MemoryConfig.from_settings()
        self.consolidator = consolidator or MemoryConsolidator(
            dedup_threshold=self.config.dedup_threshold
        )
        self.ranker = ranker or MemoryRanker()

    async def build_context_block(self, request: MemorySearchRequest) -> str:
        items = await self.recall_ranked(request)
        return self.format_context_block(items)

    def format_context_block(self, items: list[MemoryItem]) -> str:
        retrieved_memory_count.inc(len(items))
        if not items:
            return ""

        lines: list[str] = [MEMORY_CONTEXT_HEADER]
        budget_chars = max(1, self.config.context_token_budget) * _CHARS_PER_TOKEN
        used = len(lines[0])
        dropped = 0
        for index, item in enumerate(items, start=1):
            memory_type = item.metadata.memory_type.value
            label = _TYPE_LABELS.get(memory_type, memory_type)
            citation = f"[memory:{item.id}]"
            level = item.metadata.memory_level.value
            source = item.metadata.source_ref or item.metadata.source.value
            temporal = _temporal_label(item)
            suffix = f" source={source}" if source else ""
            line = f"{index}. {citation} ({level}/{label}) {item.content}{suffix}{temporal}"
            if used + len(line) + 1 > budget_chars:
                dropped += 1
                continue
            used += len(line) + 1
            lines.append(line)
        if dropped:
            memory_context_truncated.inc(dropped)
        if len(lines) == 1:
            return ""
        return "\n".join(lines)

    async def recall_ranked(self, request: MemorySearchRequest) -> list[MemoryItem]:
        levels = request.memory_levels or list(RETRIEVAL_ORDER)
        ordered_levels = [level for level in RETRIEVAL_ORDER if level in levels]
        if not ordered_levels:
            return []

        limit = min(request.limit or self.config.top_k, self.config.top_k)
        search_request = replace(request, memory_levels=ordered_levels, limit=limit)
        collected = await self.memory_service.recall(search_request)
        if not collected:
            return []

        deduped = self._dedupe(collected)
        deduped = self.consolidator.mark_contradictions(deduped)
        ranked = self.ranker.rank(
            deduped,
            query=request.query,
            limit=limit,
            hybrid_enabled=self.config.hybrid_search_enabled,
        )
        memory_retrieval_ranked.inc(len(ranked))
        return ranked

    @staticmethod
    def _dedupe(items: list[MemoryItem]) -> list[MemoryItem]:
        seen_ids: set[str] = set()
        seen_hashes: set[str] = set()
        unique: list[MemoryItem] = []
        for item in items:
            content_hash = memory_content_hash(item.content)
            if item.id in seen_ids or content_hash in seen_hashes:
                continue
            seen_ids.add(item.id)
            seen_hashes.add(content_hash)
            unique.append(item)
        return unique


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
    ) -> list[MemoryItem]: ...


__all__ = [
    "LEVEL_WEIGHTS",
    "RETRIEVAL_ORDER",
    "MemoryContextBuilder",
    "MemoryServiceProtocol",
    "memory_recency_weight",
]
