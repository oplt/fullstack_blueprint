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

from backend.modules.memory.domain import MemoryItem
from backend.modules.memory.entities import entity_overlap, extract_entities

_TOKEN = re.compile(r"[\w]+(?:-[\w]+)*", re.UNICODE)
_QUESTION_WORDS = frozenset(
    [
        "a",
        "an",
        "the",
        "i",
        "we",
        "you",
        "is",
        "are",
        "do",
        "does",
        "how",
        "what",
        "which",
        "should",
        "can",
        "could",
        "would",
        "to",
        "for",
        "of",
        "and",
        "in",
        "on",
        "it",
    ]
)


def token_set(text: str) -> set[str]:
    return {token.casefold() for token in _TOKEN.findall(text or "") if token}


def lexical_terms(text: str) -> set[str]:
    return {token for token in token_set(text) - _QUESTION_WORDS if len(token) > 1}


def lexical_overlap(query: str, content: str) -> float:
    """Token containment score in ``[0, 1]`` (also works for non-Latin text)."""

    query_tokens = lexical_terms(query)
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
    valid_from = item.metadata.valid_from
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


@dataclass(frozen=True, slots=True)
class MemoryRankingWeights:
    relevance: float = 0.55
    importance: float = 0.15
    confidence: float = 0.1
    recency: float = 0.1
    context: float = 0.1
    fusion: float = 0.2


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
        project_id: str | None = None,
    ) -> list[MemoryItem]:
        if not items:
            return []

        valid_items = [item for item in items if temporal_validity(item, now=now)]
        if not valid_items:
            return []

        relevance = self._relevance_scores(valid_items, query=query, hybrid_enabled=hybrid_enabled)
        fusion = self._fusion_scores(valid_items)
        scored: list[tuple[float, MemoryItem]] = []
        for item in valid_items:
            semantic = relevance.get(item.id, 0.0)
            importance = max(0.0, min(1.0, item.metadata.importance))
            confidence = max(0.0, min(1.0, item.metadata.confidence))
            seen = item.metadata.last_confirmed_at or item.metadata.last_seen_at or item.created_at
            recency = memory_recency_weight(seen)
            # Priors only refine an actual relevance signal; they cannot create one.
            prior = (
                self.weights.importance * importance
                + self.weights.confidence * confidence
                + self.weights.recency * recency
                + (
                    self.weights.context
                    if project_id and item.metadata.project_id == project_id
                    else 0
                )
            )
            item.relevance_score = semantic
            item.fusion_score = fusion.get(item.id, 0.0)
            item.metadata.provenance["relevance_status"] = self._relevance_status(
                item, query=query, hybrid_enabled=hybrid_enabled
            )
            final = (
                semantic * (self.weights.relevance + prior)
                + self.weights.fusion * item.fusion_score
            )
            item.ranking_score = round(final, 6)
            scored.append((round(final, 6), item))

        scored.sort(key=lambda entry: (-entry[0], entry[1].id))
        ordered = [item for _score, item in scored]
        return ordered[:limit] if limit is not None else ordered

    @staticmethod
    def _relevance_status(item: MemoryItem, *, query: str | None, hybrid_enabled: bool) -> str:
        if normalized_provider_score(item) is not None:
            return "calibrated"
        if query and hybrid_enabled:
            lexical = lexical_overlap(query, item.content)
            entities = entity_overlap(
                extract_entities(query), item.metadata.entities or extract_entities(item.content)
            )
            if lexical > 0 or entities > 0:
                return "heuristic"
        return "unavailable"

    @staticmethod
    def _fusion_scores(items: list[MemoryItem]) -> dict[str, float]:
        channels = sorted({channel for item in items for channel in item.channel_ranks})
        rankings: list[list[str]] = []
        for channel in channels:
            ranked = sorted(
                (item for item in items if channel in item.channel_ranks),
                key=lambda item: (item.channel_ranks[channel], item.id),
            )
            rankings.append([item.id for item in ranked])
        if not rankings:
            return {}
        fused = dict(reciprocal_rank_fusion(rankings))
        best = len(rankings) / 61
        return {item_id: min(1.0, score / best) for item_id, score in fused.items()}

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
            score = normalized_provider_score(item)
            if score is not None and score > 0:
                semantic[item.id] = score

        if not query:
            return semantic

        if not hybrid_enabled:
            return semantic
        query_entities = extract_entities(query)
        relevance: dict[str, float] = {}
        for item in items:
            semantic_score = semantic.get(item.id, 0.0)
            lexical_score = lexical_overlap(query, item.content)
            entity_score = entity_overlap(
                query_entities, item.metadata.entities or extract_entities(item.content)
            )
            relevance[item.id] = max(semantic_score, 0.5 * lexical_score + 0.2 * entity_score)
        return relevance


def normalized_provider_score(item: MemoryItem) -> float | None:
    """Normalize declared metrics only; opaque scores remain ranks, not relevance."""
    if item.score is None or isinstance(item.score, bool):
        return None
    try:
        score = float(item.score)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(score):
        return None
    bounds = {
        "cosine_distance": (0, 2),
        "cosine_similarity": (-1, 1),
        "similarity": (0, 1),
        "relevance": (0, 1),
    }.get(item.score_kind)
    if bounds is None or not bounds[0] <= score <= bounds[1]:
        return None
    return max(0.0, 1.0 - score if item.score_kind == "cosine_distance" else score)


def has_semantic_signal(item: MemoryItem) -> bool:
    if item.score_kind == "opaque":
        try:
            return (
                item.score is not None
                and math.isfinite(float(item.score))
                and float(item.score) > 0
            )
        except (ValueError, TypeError):
            return False
    return (normalized_provider_score(item) or 0) > 0


__all__ = [
    "MemoryRanker",
    "MemoryRankingWeights",
    "lexical_overlap",
    "memory_recency_weight",
    "reciprocal_rank_fusion",
    "temporal_validity",
    "token_set",
]
