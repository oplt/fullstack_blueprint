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


def test_opaque_score_stays_a_rank_not_a_relevance_score() -> None:
    record = _item("opaque", "The user enjoys hiking.", score=0.9)
    record.score_kind = "opaque"
    record.channel_ranks = {"semantic": 1}

    MemoryRanker().rank([record], query="How does deployment work?", hybrid_enabled=True)

    assert record.relevance_score == 0
    assert record.metadata.provenance["relevance_status"] == "unavailable"
    assert record.fusion_score > 0
    assert record.ranking_score > 0


def test_calibrated_and_lexical_signals_have_explicit_relevance_status() -> None:
    calibrated = _item("calibrated", "unrelated content", score=0.8)
    calibrated.score_kind = "relevance"
    lexical = _item("lexical", "Deploy FastAPI with PostgreSQL.", score=None)

    MemoryRanker().rank([calibrated, lexical], query="FastAPI deployment")

    assert calibrated.metadata.provenance["relevance_status"] == "calibrated"
    assert lexical.metadata.provenance["relevance_status"] == "heuristic"


def test_fusion_rewards_candidates_present_in_multiple_channels() -> None:
    both = _item("both", "unrelated", score=None)
    both.channel_ranks = {"semantic": 1, "lexical": 1}
    one = _item("one", "unrelated", score=None)
    one.channel_ranks = {"semantic": 2}

    ranked = MemoryRanker().rank([one, both], hybrid_enabled=False)

    assert ranked[0].id == "both"
    assert ranked[0].fusion_score > ranked[1].fusion_score


def test_opaque_paraphrase_with_zero_word_overlap_fails_closed_for_prompt() -> None:
    """Semantic paraphrase returned by provider with opaque score must not
    invent relevance when there is no lexical or entity overlap."""
    ranker = MemoryRanker()
    paraphrase = _item("para", "brief replies are best", score=0.9)
    paraphrase.score_kind = "opaque"
    paraphrase.channel_ranks = {"semantic:user": 1}

    ranked = ranker.rank([paraphrase], query="How should I deploy FastAPI?", hybrid_enabled=True)

    assert ranked[0].relevance_score == 0.0
    assert ranked[0].metadata.provenance["relevance_status"] == "unavailable"
    # Retained in search UI with ranking from fusion+priors, but not trusted for prompt.
    assert ranked[0].ranking_score >= 0.0


def test_opaque_score_does_not_grant_relevance_for_unrelated_content() -> None:
    """High opaque score on unrelated content must not produce positive relevance."""
    ranker = MemoryRanker()
    unrelated = _item("unrelated", "I enjoy hiking in the mountains.", score=0.99)
    unrelated.score_kind = "opaque"
    unrelated.channel_ranks = {"semantic:user": 1}

    relevance = ranker._relevance_scores(
        [unrelated], query="FastAPI deployment", hybrid_enabled=True
    )

    assert relevance["unrelated"] == 0.0


def test_out_of_range_opaque_score_is_not_normalized() -> None:
    """Out-of-range opaque score must not produce calibrated relevance."""
    ranker = MemoryRanker()
    high = _item("high", "unrelated hiking content", score=1.5)
    high.score_kind = "opaque"
    low = _item("low", "unrelated hiking content", score=-0.5)
    low.score_kind = "opaque"

    relevance = ranker._relevance_scores([high, low], query="FastAPI", hybrid_enabled=True)

    assert relevance["high"] == 0.0
    assert relevance["low"] == 0.0


def test_natural_language_query_matches_via_lexical_overlap() -> None:
    """Natural-language query with stopwords should still match on content terms."""
    ranker = MemoryRanker()
    match = _item("match", "The user deploys FastAPI behind nginx.", score=None)
    no_match = _item("nomatch", "I enjoy hiking.", score=None)

    ranked = ranker.rank(
        [match, no_match],
        query="How should I deploy the FastAPI service?",
        hybrid_enabled=True,
    )

    assert ranked[0].id == "match"
    assert ranked[0].relevance_score > 0
    assert ranked[1].relevance_score == 0.0


def test_multilingual_stopwords_do_not_block_keyword_match() -> None:
    """Query with non-English stopwords should still match content terms."""
    ranker = MemoryRanker()
    match = _item("match", "De dossier staat in PostgreSQL.", score=None)
    ranked = ranker.rank([match], query="Welke database bewaart het dossier?", hybrid_enabled=True)
    assert ranked[0].relevance_score > 0


def test_entity_only_retrieval_gives_relevance_without_word_overlap() -> None:
    """Entity match alone should give relevance even when no query words overlap."""
    ranker = MemoryRanker()
    item = _item("entity-item", "The user uses the relational database system.", score=None)
    item.metadata.entities = ["PostgreSQL"]
    item.channel_ranks = {"semantic:user": 1}

    ranked = ranker.rank([item], query="PostgreSQL", hybrid_enabled=True)

    assert ranked[0].relevance_score > 0
    assert ranked[0].metadata.provenance["relevance_status"] == "heuristic"


def test_project_scope_context_boosts_same_project_items() -> None:
    """Items in the same project as the query get a context prior boost."""
    ranker = MemoryRanker()
    same_project = _item("same", "The deployment uses ID-9472.", score=0.2)
    same_project.metadata.memory_level = MemoryLevel.PROJECT
    same_project.metadata.project_id = "proj-1"
    other_project = _item("other", "The deployment uses ID-9472.", score=0.2)
    other_project.metadata.memory_level = MemoryLevel.PROJECT
    other_project.metadata.project_id = "proj-2"

    ranked = ranker.rank(
        [same_project, other_project],
        query="ID-9472",
        hybrid_enabled=True,
        project_id="proj-1",
    )

    assert ranked[0].id == "same"
    assert ranked[0].ranking_score > ranked[1].ranking_score
