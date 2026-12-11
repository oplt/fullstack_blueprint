"""Exact identity rules and non-destructive semantic consolidation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from backend.modules.memory.domain import (
    ConsolidationOperation,
    MemoryCandidate,
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryType,
)
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.ranking import has_semantic_signal, normalized_provider_score

if TYPE_CHECKING:
    from backend.modules.memory.config import MemoryConfig
    from backend.modules.memory.extraction import GenerationGateway

# Historical/episodic memories accumulate; they are never superseded by value.
_IMMUTABLE_HISTORY_TYPES: frozenset[MemoryType] = frozenset({MemoryType.EPISODIC, MemoryType.EVENT})

_TOKEN = re.compile(r"[\w]+", re.UNICODE)


def _tokens(text: str) -> set[str]:
    return {token.casefold() for token in _TOKEN.findall(text or "") if token}


def content_similarity(left: str, right: str) -> float:
    """Token Jaccard similarity in ``[0, 1]``, multilingual and deterministic."""

    left_tokens = _tokens(left)
    right_tokens = _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


@dataclass(frozen=True, slots=True)
class ConsolidationDecision:
    operation: ConsolidationOperation
    existing_id: str | None = None
    merged_content: str | None = None
    reason: str = ""
    relations: tuple[dict[str, Any], ...] = ()


def canonical_scope_key(meta: MemoryMetadata) -> tuple[str, ...]:
    scope = meta.scope.value if meta.scope else ""
    if meta.memory_level == MemoryLevel.USER:
        return (meta.user_id, meta.memory_level.value, meta.memory_type.value, scope)
    if meta.memory_level == MemoryLevel.AGENT:
        return (
            meta.user_id,
            meta.memory_level.value,
            meta.memory_type.value,
            meta.agent_id or "",
            scope,
        )
    if meta.memory_level == MemoryLevel.PROJECT:
        return (
            meta.user_id,
            meta.memory_level.value,
            meta.memory_type.value,
            meta.project_id or "",
            scope,
        )
    if meta.memory_level == MemoryLevel.SESSION:
        return (
            meta.user_id,
            meta.memory_level.value,
            meta.memory_type.value,
            meta.agent_id or "",
            meta.run_id or "",
            meta.project_id or "",
            scope,
        )
    return (
        meta.user_id,
        meta.memory_level.value,
        meta.memory_type.value,
        meta.project_id or "",
        meta.run_id or "",
        scope,
    )


def exact_memory_key(item: MemoryItem) -> tuple[str, ...]:
    meta = item.metadata
    scope = canonical_scope_key(meta)
    if meta.memory_type in _IMMUTABLE_HISTORY_TYPES:
        return (*scope, item.id)
    expiry = requested_expiry(meta)
    return (
        *scope,
        memory_content_hash(item.content),
        meta.valid_from.isoformat() if meta.valid_from else "",
        expiry.isoformat() if expiry else "",
    )


def eligible_memory(item: MemoryItem, *, now: datetime | None = None) -> bool:
    """Only live registry-authorized records may participate in consolidation."""
    expiry = item.metadata.expires_at
    return item.metadata.provenance.get("status", "active") == "active" and (
        expiry is None or expiry > (now or datetime.now(UTC))
    )


def requested_expiry_value(provenance: dict | None, fallback: datetime | None):
    if not isinstance(provenance, dict) or "requested_expires_at" not in provenance:
        return fallback
    raw = provenance.get("requested_expires_at")
    if raw is None:
        return None
    if isinstance(raw, str):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return fallback
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return fallback


def requested_expiry(metadata: MemoryMetadata) -> datetime | None:
    """Compare explicit validity, not generated retention timestamps."""
    return requested_expiry_value(metadata.provenance, metadata.expires_at)


class MemoryConsolidator:
    """Deduplicate result sets and decide how a candidate relates to existing data."""

    def __init__(
        self,
        *,
        dedup_threshold: float = 0.92,
        merge_threshold: float = 0.6,
    ):
        if not 0.0 <= dedup_threshold <= 1.0:
            raise ValueError("dedup_threshold must be within [0, 1]")
        if not 0.0 <= merge_threshold <= 1.0:
            raise ValueError("merge_threshold must be within [0, 1]")
        self.dedup_threshold = dedup_threshold
        self.merge_threshold = merge_threshold

    # -- result-set deduplication -------------------------------------------
    def consolidate(self, items: list[MemoryItem]) -> list[MemoryItem]:
        """Collapse exact duplicates, keeping the best version of each memory."""

        if not items:
            return []

        grouped: dict[tuple[str, ...], MemoryItem] = {}
        for item in items:
            content_key = exact_memory_key(item)
            existing = grouped.get(content_key)
            winner = self._prefer(existing, item) if existing else item
            if existing:
                for source in (existing, item):
                    for channel, rank in source.channel_ranks.items():
                        winner.channel_ranks[channel] = min(
                            rank,
                            winner.channel_ranks.get(channel, rank),
                        )
            grouped[content_key] = winner
        return list(grouped.values())

    def mark_contradictions(self, items: list[MemoryItem]) -> list[MemoryItem]:
        """Preserve unresolved conflicts until a verified relation exists."""
        by_id = {item.id: item for item in items}
        conflicts: dict[str, set[str]] = {item.id: set() for item in items}
        for item in items:
            relations = item.metadata.provenance.get("consolidation", [])
            if not isinstance(relations, list):
                continue
            for relation in relations:
                if not isinstance(relation, dict) or relation.get("relation") != "contradicts":
                    continue
                target_id = relation.get("existing_id")
                target = by_id.get(target_id) if isinstance(target_id, str) else None
                if (
                    target
                    and target.id != item.id
                    and canonical_scope_key(target.metadata) == canonical_scope_key(item.metadata)
                ):
                    conflicts[item.id].add(target.id)
                    conflicts[target.id].add(item.id)
        for item in items:
            item.metadata.provenance.pop("conflicts_with", None)
            if conflicts[item.id]:
                item.metadata.provenance["conflicts_with"] = sorted(conflicts[item.id])
        return items

    # -- candidate vs. existing ---------------------------------------------
    def decide(
        self,
        candidate: MemoryCandidate,
        existing: list[MemoryItem],
        *,
        now: datetime | None = None,
    ) -> ConsolidationDecision:
        if not existing:
            return ConsolidationDecision(ConsolidationOperation.ADD, reason="no_existing_memories")

        candidate_hash = memory_content_hash(candidate.content)
        for item in existing:
            if (
                eligible_memory(item, now=now)
                and candidate.valid_from == item.metadata.valid_from
                and candidate.expires_at == requested_expiry(item.metadata)
                and candidate.memory_type not in _IMMUTABLE_HISTORY_TYPES
                and item.metadata.memory_type == candidate.memory_type
                and memory_content_hash(item.content) == candidate_hash
            ):
                return ConsolidationDecision(
                    ConsolidationOperation.NONE,
                    existing_id=item.id,
                    reason="exact_duplicate",
                )

        # Lexical overlap cannot prove entailment, contradiction, or identity.
        return ConsolidationDecision(ConsolidationOperation.ADD, reason="unverified_relation")

    async def decide_semantic(
        self,
        candidate: MemoryCandidate,
        existing: list[MemoryItem],
        *,
        gateway: GenerationGateway | None = None,
        config: MemoryConfig | None = None,
    ) -> ConsolidationDecision:
        """Use semantic evidence only after deterministic eligibility checks."""
        from backend.modules.memory.relations import classify_relations  # noqa: PLC0415

        if candidate.inferred or candidate.requires_confirmation:
            return ConsolidationDecision(ConsolidationOperation.ADD, reason="confirmation_required")
        decision = self.decide(candidate, existing)
        if decision.operation != ConsolidationOperation.ADD:
            return decision
        eligible = [
            item
            for item in existing
            if eligible_memory(item)
            and item.metadata.memory_type == candidate.memory_type
            and candidate.memory_type not in _IMMUTABLE_HISTORY_TYPES
        ]
        return await classify_relations(candidate, eligible, gateway=gateway, config=config)

    # -- helpers -------------------------------------------------------------
    @staticmethod
    def _recency_sort_key(item: MemoryItem) -> tuple[float, float, float]:
        seen = item.metadata.last_confirmed_at or item.metadata.last_seen_at or item.created_at
        timestamp = seen.timestamp() if seen else 0.0
        return (timestamp, item.metadata.importance, item.metadata.confidence)

    def _prefer(self, left: MemoryItem, right: MemoryItem) -> MemoryItem:
        def priority(item: MemoryItem):
            return (
                has_semantic_signal(item),
                normalized_provider_score(item) or 0,
                *self._recency_sort_key(item),
            )

        return left if priority(left) >= priority(right) else right


__all__ = [
    "ConsolidationDecision",
    "MemoryConsolidator",
    "content_similarity",
]
