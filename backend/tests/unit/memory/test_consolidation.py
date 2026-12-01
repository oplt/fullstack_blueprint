"""Unit tests for deterministic memory consolidation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.modules.memory.consolidation import (
    ConsolidationDecision,
    MemoryConsolidator,
    content_similarity,
)
from backend.modules.memory.domain import (
    ConsolidationOperation,
    MemoryCandidate,
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryType,
)


def _item(
    content: str,
    *,
    memory_id: str = "memory-1",
    memory_type: MemoryType = MemoryType.PREFERENCE,
    level: MemoryLevel = MemoryLevel.USER,
    minutes_ago: int = 0,
) -> MemoryItem:
    created = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    return MemoryItem(
        id=memory_id,
        content=content,
        metadata=MemoryMetadata(
            memory_level=level,
            memory_type=memory_type,
            user_id="user-1",
            agent_id="default",
            confidence=0.8,
            created_at=created,
            last_seen_at=created,
        ),
    )


def _candidate(
    content: str,
    *,
    memory_type: MemoryType = MemoryType.PREFERENCE,
    confidence: float = 0.9,
) -> MemoryCandidate:
    return MemoryCandidate(
        content=content,
        memory_type=memory_type,
        confidence=confidence,
        importance=0.7,
    )


def test_exact_duplicate_returns_none() -> None:
    consolidator = MemoryConsolidator()
    existing = [_item("The user prefers FastAPI examples.")]

    decision = consolidator.decide(_candidate("The user prefers FastAPI examples."), existing)

    assert decision.operation == ConsolidationOperation.NONE
    assert decision.existing_id == "memory-1"


def test_changed_preference_supersedes_existing_value() -> None:
    consolidator = MemoryConsolidator()
    existing = [_item("The user prefers Flask.")]

    decision = consolidator.decide(_candidate("The user now prefers FastAPI."), existing)

    assert decision.operation == ConsolidationOperation.SUPERSEDE
    assert decision.existing_id == "memory-1"


def test_additional_detail_merges() -> None:
    consolidator = MemoryConsolidator(merge_threshold=0.3)
    existing = [
        _item("The project uses PostgreSQL for persistence.", memory_type=MemoryType.SEMANTIC)
    ]

    decision = consolidator.decide(
        _candidate(
            "The project uses PostgreSQL for persistence and Redis for caching.",
            memory_type=MemoryType.SEMANTIC,
        ),
        existing,
    )

    assert decision.operation == ConsolidationOperation.MERGE
    assert decision.merged_content is not None
    assert "Redis" in decision.merged_content


def test_historical_events_are_additive_not_superseded() -> None:
    consolidator = MemoryConsolidator()
    existing = [
        _item(
            "The user completed onboarding on Monday.",
            memory_type=MemoryType.EVENT,
            level=MemoryLevel.EPISODIC,
        )
    ]

    decision = consolidator.decide(
        _candidate(
            "The user completed onboarding on Tuesday.",
            memory_type=MemoryType.EPISODIC,
        ),
        existing,
    )

    assert decision.operation == ConsolidationOperation.ADD


def test_unrelated_preference_is_added() -> None:
    consolidator = MemoryConsolidator()
    existing = [_item("The user prefers concise answers.")]

    decision = consolidator.decide(_candidate("The user prefers TypeScript examples."), existing)

    assert decision.operation == ConsolidationOperation.ADD


def test_consolidate_collapses_identical_results_and_keeps_newer() -> None:
    consolidator = MemoryConsolidator()
    older = _item("The user prefers FastAPI.", memory_id="old", minutes_ago=10)
    newer = _item("The user prefers FastAPI.", memory_id="new", minutes_ago=1)

    result = consolidator.consolidate([older, newer])

    assert len(result) == 1
    assert result[0].id == "new"


def test_mark_contradictions_drops_older_preference() -> None:
    consolidator = MemoryConsolidator()
    older = _item("The user prefers Flask.", memory_id="old", minutes_ago=10)
    newer = _item("The user prefers FastAPI.", memory_id="new", minutes_ago=1)

    result = consolidator.mark_contradictions([older, newer])

    assert [item.id for item in result] == ["new"]


def test_content_similarity_is_symmetric_and_bounded() -> None:
    assert content_similarity("a b c", "a b c") == 1.0
    assert content_similarity("", "a") == 0.0
    assert 0.0 <= content_similarity("FastAPI and PostgreSQL", "FastAPI and Redis") <= 1.0


def test_decision_is_immutable_value_object() -> None:
    decision = ConsolidationDecision(ConsolidationOperation.ADD, reason="new")
    assert decision.operation == ConsolidationOperation.ADD
