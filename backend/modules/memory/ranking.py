"""Memory-specific relevance scoring and hybrid rank fusion.

The ranking layer is deterministic and provider-independent. It never treats a
missing score as a heuristic 0.5: a legitimate zero stays zero, and absent
signals are handled explicitly.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime

from backend.modules.memory.domain import MemoryItem, MemoryLevel
from backend.modules.memory.entities import entity_overlap, extract_entities

_TOKEN = re.compile(r"[\w]+", re.UNICODE)


def token_set(text: str) -> set[str]:
    return {token.casefold() for token in _TOKEN.findall(text or "") if token}


def lexical_overlap(query: str, content: str) -> float:
    """Token containment score in ``[0, 1]`` (also works for non-Latin text)."""

    query_tokens = token_set(query)
    content_tokens = token_set(content)
    if not query_tokens or not content_tokens:
        return 0.0
    return len(query_tokens & content_tokens) / len(query_tokens)


def reciprocal_rank_fusion(
    rankings: list[list[str]],
    *,
    k: int = 60,
) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion over ordered id lists.

    Returns ``(id, score)`` sorted by descending score with a stable tie-break.
    Duplicate ids inside one ranking are counted once.
    """

    scores: dict[str, float] = {}
    for ranking in rankings:
        seen: set[str] = set()
        for rank, item_id in enumerate(ranking, start=1):
            if item_id in seen:
                continue
            seen.add(item_id)
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], str(item[0])))


def memory_recency_weight(timestamp: datetime | None, *, half_life_days: float = 90.0) -> float:
    """Exponential recency weight in ``(0, 1]``; neutral when unknown."""

    if timestamp is None:
        return 0.0
    seen = timestamp
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=UTC)
    age_days = max(0.0, (datetime.now(UTC) - seen).total_seconds() / 86400.0)
    if half_life_days <= 0:
        return 1.0
    return math.exp(-age_days * math.log(2) / half_life_days)


def temporal_validity(item: MemoryItem, *, now: datetime | None = None) -> bool:
    current = now or datetime.now(UTC)
    valid_from = item.metadata.occurred_at or item.metadata.created_at
    if valid_from is not None:
        normalized = valid_from if valid_from.tzinfo else valid_from.replace(tzinfo=UTC)
        if normalized > current:
            return False
    expires_at = item.metadata.expires_at
    if expires_at is not None:
        normalized_expiry = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
        if normalized_expiry <= current:
            return False
    return True


LEVEL_WEIGHTS: dict[MemoryLevel, float] = {
    MemoryLevel.USER: 1.0,
    MemoryLevel.PROJECT: 0.9,
    MemoryLevel.SESSION: 0.7,
    MemoryLevel.AGENT: 0.65,
    MemoryLevel.EPISODIC: 0.55,
}


@dataclass(frozen=True, slots=True)
class MemoryRankingWeights:
    relevance: float = 0.55
    importance: float = 0.15
    confidence: float = 0.1
    recency: float = 0.1
    level: float = 0.1


class MemoryRanker:
    """Fuse vector, lexical and entity signals into one stable ordering."""

    def __init__(self, weights: MemoryRankingWeights | None = None):
        self.weights = weights or MemoryRankingWeights()

    def rank(
        self,
        items: list[MemoryItem],
        *,
        query: str | None = None,
        limit: int | None = None,
        hybrid_enabled: bool = True,
        now: datetime | None = None,
    ) -> list[MemoryItem]:
        if not items:
            return []

        valid_items = [item for item in items if temporal_validity(item, now=now)]
        if not valid_items:
            return []

        relevance = self._relevance_scores(valid_items, query=query, hybrid_enabled=hybrid_enabled)
        scored: list[tuple[float, MemoryItem]] = []
        for item in valid_items:
            semantic = relevance.get(item.id, 0.0)
            importance = max(0.0, min(1.0, item.metadata.importance))
            confidence = max(0.0, min(1.0, item.metadata.confidence))
            seen = item.metadata.last_confirmed_at or item.metadata.last_seen_at or item.created_at
            recency = memory_recency_weight(seen)
            level_weight = LEVEL_WEIGHTS.get(item.metadata.memory_level, 0.5)
            final = (
                self.weights.relevance * semantic
                + self.weights.importance * importance
                + self.weights.confidence * confidence
                + self.weights.recency * recency
                + self.weights.level * level_weight
            )
            scored.append((round(final, 6), item))

        scored.sort(key=lambda entry: (-entry[0], entry[1].id))
        ordered = [item for _score, item in scored]
        return ordered[:limit] if limit is not None else ordered

    def _relevance_scores(
        self,
        items: list[MemoryItem],
        *,
        query: str | None,
        hybrid_enabled: bool,
    ) -> dict[str, float]:
        # Explicit None handling: a real zero must remain zero.
        semantic: dict[str, float] = {}
        for item in items:
            if item.score is None:
                continue
            semantic[item.id] = max(0.0, min(1.0, float(item.score)))

        if not query:
            return semantic

        query_entities = extract_entities(query)
        lexical_order = sorted(
            items,
            key=lambda item: (-lexical_overlap(query, item.content), item.id),
        )
        entity_order = sorted(
            items,
            key=lambda item: (
                -entity_overlap(
                    query_entities,
                    item.metadata.entities or extract_entities(item.content),
                ),
                item.id,
            ),
        )
        lexical_ids = [item.id for item in lexical_order if lexical_overlap(query, item.content)]
        entity_ids = [
            item.id
            for item in entity_order
            if entity_overlap(
                query_entities,
                item.metadata.entities or extract_entities(item.content),
            )
        ]
        semantic_ids = [
            item.id
            for item in sorted(
                items,
                key=lambda item: (-(semantic.get(item.id, 0.0)), item.id),
            )
        ]

        if not hybrid_enabled:
            # Lexical only contributes when the provider supplied no scores.
            if semantic:
                return semantic
            fused = reciprocal_rank_fusion([lexical_ids, entity_ids])
        else:
            fused = reciprocal_rank_fusion([semantic_ids, lexical_ids, entity_ids])

        if not fused:
            return semantic
        top = max(score for _id, score in fused) or 1.0
        fused_scores = {item_id: score / top for item_id, score in fused}
        # A provider semantic score is a stronger absolute signal. Blend rather
        # than overwrite so a lexical-only match can still surface but cannot
        # outrank a clearly better semantic hit.
        blended: dict[str, float] = {}
        for item in items:
            semantic_score = semantic.get(item.id, 0.0)
            fused_score = fused_scores.get(item.id, 0.0)
            blended[item.id] = max(semantic_score, (0.5 * semantic_score) + (0.5 * fused_score))
        return blended


__all__ = [
    "LEVEL_WEIGHTS",
    "MemoryRanker",
    "MemoryRankingWeights",
    "lexical_overlap",
    "memory_recency_weight",
    "reciprocal_rank_fusion",
    "temporal_validity",
    "token_set",
]
