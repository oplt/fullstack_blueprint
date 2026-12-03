"""Unit tests for memory ranking and hybrid fusion."""

from __future__ import annotations

from datetime import UTC, datetime

from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemoryMetadata, MemoryType
from backend.modules.memory.ranking import (
    MemoryRanker,
    reciprocal_rank_fusion,
    temporal_validity,
)


def _item(  # noqa: PLR0913
    memory_id: str,
    content: str,
    *,
    score: float | None,
    level: MemoryLevel = MemoryLevel.USER,
    confidence: float = 0.8,
    importance: float = 0.5,
    expires_at: datetime | None = None,
) -> MemoryItem:
    return MemoryItem(
        id=memory_id,
        content=content,
        score=score,
        metadata=MemoryMetadata(
            memory_level=level,
            memory_type=MemoryType.SEMANTIC,
            user_id="user-1",
            agent_id="default",
            confidence=confidence,
            importance=importance,
            created_at=datetime.now(UTC),
            expires_at=expires_at,
        ),
    )


def test_zero_score_is_not_replaced_with_heuristic_half() -> None:
    ranker = MemoryRanker()
    zero = _item("zero", "unrelated content", score=0.0)
    low = _item("low", "unrelated content", score=0.05)

    ranked = ranker.rank([zero, low], hybrid_enabled=False)

    assert [item.id for item in ranked] == ["low", "zero"]


def test_nonfinite_and_zero_scores_do_not_gain_semantic_rank_credit() -> None:
    ranker = MemoryRanker()
    items = [
        _item("nan", "unrelated", score=float("nan")),
        _item("zero", "unrelated", score=0.0),
        _item("match", "FastAPI deployment", score=0.2),
    ]

    relevance = ranker._relevance_scores(items, query="FastAPI", hybrid_enabled=True)

    assert relevance["match"] > 0
    assert relevance.get("nan", 0) == 0
    assert relevance.get("zero", 0) == 0


def test_weak_semantic_hit_is_not_normalized_to_full_relevance() -> None:
    ranker = MemoryRanker()
    weak = _item("weak", "unrelated content", score=0.01)

    relevance = ranker._relevance_scores([weak], query="FastAPI", hybrid_enabled=True)

    assert relevance["weak"] == 0.01


def test_lexical_only_match_enters_and_wins_without_provider_scores() -> None:
    ranker = MemoryRanker()
    unrelated = _item("a", "The user prefers concise answers.", score=None)
    matching = _item("b", "The user deploys FastAPI behind nginx.", score=None)

    ranked = ranker.rank(
        [unrelated, matching],
        query="How should I deploy FastAPI?",
        hybrid_enabled=True,
    )

    assert ranked[0].id == "b"


def test_temporal_validity_filters_expired_memories() -> None:
    ranker = MemoryRanker()
    expired = _item(
        "expired",
        "This preference expired.",
        score=1.0,
        expires_at=datetime(2020, 1, 1, tzinfo=UTC),
    )
    active = _item("active", "This preference is current.", score=0.1)

    ranked = ranker.rank([expired, active])

    assert [item.id for item in ranked] == ["active"]
    assert temporal_validity(expired) is False


def test_future_event_time_does_not_hide_current_memory() -> None:
    item = _item("future", "The appointment is scheduled.", score=0.5)
    item.metadata.occurred_at = datetime(2099, 1, 1, tzinfo=UTC)
    assert temporal_validity(item) is True


def test_reciprocal_rank_fusion_rewards_multiple_rankings() -> None:
    fused = reciprocal_rank_fusion([["a", "b"], ["b", "c"]])

    scores = dict(fused)
    assert scores["b"] > scores["a"]
    assert scores["b"] > scores["c"]


def test_reciprocal_rank_fusion_is_stable_and_counts_once_per_list() -> None:
    fused = reciprocal_rank_fusion([["a", "a", "b"]])

    assert [item_id for item_id, _score in fused] == ["a", "b"]
