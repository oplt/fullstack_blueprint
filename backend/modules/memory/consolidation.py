"""Deterministic memory consolidation and conflict resolution.

Consolidation is intentionally conservative. Deterministic rules handle the
common cases (exact duplicate, changed preference, additional detail, historical
events). An LLM-assisted consolidation step can be layered on top, but it may
only *propose* an operation: every proposal is validated here and by the memory
service before persistence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.modules.memory.domain import (
    ConsolidationOperation,
    MemoryCandidate,
    MemoryItem,
    MemoryType,
)
from backend.modules.memory.governance import canonical_memory_content, memory_content_hash

# Types whose current value can be replaced by a newer statement.
_MUTABLE_TYPES: frozenset[MemoryType] = frozenset(
    {
        MemoryType.PREFERENCE,
        MemoryType.SEMANTIC,
        MemoryType.FACT,
        MemoryType.GOAL,
        MemoryType.PROJECT,
        MemoryType.PROJECT_CONTEXT,
        MemoryType.DECISION,
        MemoryType.PROCEDURAL,
        MemoryType.INSTRUCTION,
        MemoryType.SKILL_LEVEL,
        MemoryType.WARNING,
    }
)

# Historical/episodic memories accumulate; they are never superseded by value.
_IMMUTABLE_HISTORY_TYPES: frozenset[MemoryType] = frozenset({MemoryType.EPISODIC, MemoryType.EVENT})

_NEGATIONS: tuple[str, ...] = ("not ", "no longer ", "don't ", "do not ", "never ")

_PREFERENCE_PATTERN = re.compile(
    r"(?i)\b(?:prefer|prefers|like|likes|want|wants|use|uses|using|choose|chose|decided(?:\s+on)?)\b\s+(.+)"
)

_TOKEN = re.compile(r"[\w]+", re.UNICODE)

_STYLE_PREFERENCE_WORDS: frozenset[str] = frozenset(
    {
        "concise",
        "detailed",
        "verbose",
        "brief",
        "beginner",
        "advanced",
        "simple",
        "examples",
        "explanations",
        "answers",
        "responses",
    }
)

# When a preference target cannot be categorised, require strong whole-content
# similarity before treating it as a replacement rather than a new preference.
PREFERENCE_FULL_CONTENT_SIMILARITY: float = 0.6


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

        grouped: dict[str, MemoryItem] = {}
        for item in items:
            content_key = memory_content_hash(item.content)
            existing = grouped.get(content_key)
            grouped[content_key] = self._prefer(existing, item) if existing else item
        return list(grouped.values())

    def mark_contradictions(self, items: list[MemoryItem]) -> list[MemoryItem]:
        """Drop older memories superseded by a newer conflicting statement.

        Applies only to mutable, non-historical categories and requires strong
        lexical overlap plus an explicit negation or changed preference target,
        so unrelated memories with the same type are never removed.
        """

        if not items:
            return []

        grouped: dict[tuple[str, str], list[MemoryItem]] = {}
        for item in items:
            if item.metadata.memory_type in _IMMUTABLE_HISTORY_TYPES:
                continue
            key = (item.metadata.memory_type.value, item.metadata.memory_level.value)
            grouped.setdefault(key, []).append(item)

        superseded_ids: set[str] = set()
        for group in grouped.values():
            ordered = sorted(group, key=self._recency_sort_key, reverse=True)
            for index, newer in enumerate(ordered):
                for older in ordered[index + 1 :]:
                    if older.id in superseded_ids:
                        continue
                    if self._contradicts(newer.content, older.content):
                        superseded_ids.add(older.id)

        return [item for item in items if item.id not in superseded_ids]

    # -- candidate vs. existing ---------------------------------------------
    def decide(
        self,
        candidate: MemoryCandidate,
        existing: list[MemoryItem],
        *,
        now=None,  # noqa: ARG002 - reserved for temporal policy
    ) -> ConsolidationDecision:
        if not existing:
            return ConsolidationDecision(ConsolidationOperation.ADD, reason="no_existing_memories")

        candidate_hash = memory_content_hash(candidate.content)
        candidate_content = canonical_memory_content(candidate.content)

        for item in existing:
            if memory_content_hash(item.content) == candidate_hash:
                return ConsolidationDecision(
                    ConsolidationOperation.NONE,
                    existing_id=item.id,
                    reason="exact_duplicate",
                )

        comparable = (
            existing
            if candidate.memory_type == MemoryType.SEMANTIC
            else [
                item
                for item in existing
                if item.metadata.memory_type in {candidate.memory_type, MemoryType.SEMANTIC}
            ]
        )
        if not comparable:
            comparable = existing

        best = max(comparable, key=lambda item: content_similarity(item.content, candidate_content))
        similarity = content_similarity(best.content, candidate_content)

        if similarity >= self.dedup_threshold:
            return ConsolidationDecision(
                ConsolidationOperation.NONE,
                existing_id=best.id,
                reason="semantic_duplicate",
            )

        same_type = best.metadata.memory_type == candidate.memory_type
        if (
            same_type
            and candidate.memory_type not in _IMMUTABLE_HISTORY_TYPES
            and self._extends(best.content, candidate_content)
        ):
            return ConsolidationDecision(
                ConsolidationOperation.MERGE,
                existing_id=best.id,
                merged_content=self._merge_content(best.content, candidate_content),
                reason="additional_detail",
            )

        if (
            same_type
            and candidate.memory_type in _MUTABLE_TYPES
            and self._changed_preference(best.content, candidate_content)
        ):
            return ConsolidationDecision(
                ConsolidationOperation.SUPERSEDE,
                existing_id=best.id,
                reason="updated_value",
            )

        if candidate.memory_type not in _IMMUTABLE_HISTORY_TYPES and self._contradicts(
            candidate.content, best.content
        ):
            return ConsolidationDecision(
                ConsolidationOperation.SUPERSEDE,
                existing_id=best.id,
                reason="conflicting_fact",
            )

        if (
            same_type
            and candidate.memory_type not in _IMMUTABLE_HISTORY_TYPES
            and similarity >= self.merge_threshold
        ):
            merged = self._merge_content(best.content, candidate_content)
            if (
                canonical_memory_content(merged).casefold()
                != canonical_memory_content(best.content).casefold()
            ):
                return ConsolidationDecision(
                    ConsolidationOperation.MERGE,
                    existing_id=best.id,
                    merged_content=merged,
                    reason="additional_detail",
                )
            return ConsolidationDecision(
                ConsolidationOperation.NONE,
                existing_id=best.id,
                reason="no_new_information",
            )

        return ConsolidationDecision(ConsolidationOperation.ADD, reason="new_memory")

    # -- helpers -------------------------------------------------------------
    @staticmethod
    def _recency_sort_key(item: MemoryItem) -> tuple[float, float, float]:
        seen = item.metadata.last_confirmed_at or item.metadata.last_seen_at or item.created_at
        timestamp = seen.timestamp() if seen else 0.0
        return (timestamp, item.metadata.importance, item.metadata.confidence)

    def _prefer(self, left: MemoryItem, right: MemoryItem) -> MemoryItem:
        return left if self._recency_sort_key(left) >= self._recency_sort_key(right) else right

    @staticmethod
    def _extends(existing: str, candidate: str) -> bool:
        existing_tokens = _tokens(existing)
        candidate_tokens = _tokens(candidate)
        if not existing_tokens:
            return False
        return existing_tokens < candidate_tokens

    @staticmethod
    def _merge_content(existing: str, candidate: str) -> str:
        existing_sentences = [
            part.strip() for part in re.split(r"(?<=[.!?])\s+", existing) if part.strip()
        ]
        candidate_sentences = [
            part.strip() for part in re.split(r"(?<=[.!?])\s+", candidate) if part.strip()
        ]
        seen: set[str] = set()
        merged: list[str] = []
        for sentence in (*existing_sentences, *candidate_sentences):
            key = canonical_memory_content(sentence).casefold()
            if key in seen:
                continue
            seen.add(key)
            merged.append(sentence)
        text = " ".join(merged)
        if not text.endswith((".", "!", "?")):
            text += "."
        return text

    @staticmethod
    def _preference_target(content: str) -> str | None:
        match = _PREFERENCE_PATTERN.search(content)
        if not match:
            return None
        return " ".join(match.group(1).strip().split()).casefold()

    def _changed_preference(self, existing: str, candidate: str) -> bool:
        existing_target = self._preference_target(existing)
        candidate_target = self._preference_target(candidate)
        if existing_target is None or candidate_target is None:
            return False
        if existing_target == candidate_target:
            return False
        existing_dimensions = self._preference_dimensions(existing_target)
        candidate_dimensions = self._preference_dimensions(candidate_target)
        if existing_dimensions and candidate_dimensions:
            # Only replace a preference when both statements address the same
            # dimension (e.g. technology choice or verbosity). Independent
            # preferences ("concise answers" and "TypeScript examples") coexist.
            return existing_dimensions == candidate_dimensions
        return content_similarity(existing, candidate) >= PREFERENCE_FULL_CONTENT_SIMILARITY

    @staticmethod
    def _preference_dimensions(target: str) -> set[str]:
        from backend.modules.memory.entities import TECHNOLOGY_ALIASES  # noqa: PLC0415

        tokens = _tokens(target)
        dimensions: set[str] = set()
        if tokens & set(TECHNOLOGY_ALIASES):
            dimensions.add("technology")
        if tokens & _STYLE_PREFERENCE_WORDS:
            dimensions.add("style")
        return dimensions

    def _contradicts(self, left: str, right: str) -> bool:
        left_norm = canonical_memory_content(left).casefold()
        right_norm = canonical_memory_content(right).casefold()

        for negation in _NEGATIONS:
            if negation in left_norm and right_norm.replace(negation, "") in left_norm:
                return True
            if negation in right_norm and left_norm.replace(negation, "") in right_norm:
                return True

        return self._changed_preference(left_norm, right_norm)


__all__ = [
    "ConsolidationDecision",
    "MemoryConsolidator",
    "content_similarity",
]
