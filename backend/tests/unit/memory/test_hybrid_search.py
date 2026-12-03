"""Independent retrieval, score contracts and graceful partial outcomes."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from backend.modules.memory import search as search_module
from backend.modules.memory.cache import deserialize_memory_items, serialize_memory_items
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.consolidation import MemoryConsolidator
from backend.modules.memory.domain import (
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemorySearchRequest,
    MemoryType,
)
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.retrieval import MemoryContextBuilder
from backend.tests.unit.memory.test_service_flow import _config, _registry_row, _service


def item(key="hit", content="Deploy ID-9472 with PostgreSQL.", score=0.8):
    return MemoryItem(
        id=key,
        content=content,
        score=score,
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )


@pytest.mark.parametrize("score", [None, 0, float("nan"), float("inf")])
def test_no_relevance_has_zero_final_score_even_with_high_confidence(score):
    record = item(content="I enjoy hiking.", score=score)
    record.metadata.confidence = record.metadata.importance = 1
    result = MemoryRanker().rank([record], query="ID-9472")
    assert result[0].ranking_score == 0


def test_exact_dedup_keeps_the_strongest_raw_score_and_both_channels():
    semantic = item("semantic", score=0.8)
    lexical = item("lexical", score=None)
    semantic.channel_ranks = {"semantic": 1}
    lexical.channel_ranks = {"lexical": 1}
    results = MemoryConsolidator().consolidate([lexical, semantic])
    assert len(results) == 1
    assert results[0].score == 0.8
    assert results[0].channel_ranks == {"semantic": 1, "lexical": 1}


def test_distance_score_is_converted_without_overwriting_raw_score():
    near, far = item("near", score=0.1), item("far", score=1.5)
    near.score_kind = far.score_kind = "cosine_distance"
    result = MemoryRanker().rank([far, near], hybrid_enabled=False)
    assert result[0].id == "near"
    assert result[0].score == 0.1
    assert result[0].ranking_score > result[1].ranking_score


def test_irrelevant_personal_fact_cannot_outrank_relevant_project_fact():
    personal = item("personal", "I prefer concise answers.", 0)
    personal.metadata.confidence = personal.metadata.importance = 1
    project = item("project", "The deployment uses ID-9472.", 0.2)
    project.metadata.memory_level = MemoryLevel.PROJECT
    project.metadata.project_id = "p"
    ranked = MemoryRanker().rank([personal, project], query="ID-9472")
    assert ranked[0].id == "project"


def test_question_words_do_not_make_a_personal_preference_relevant():
    record = item(content="I prefer concise answers.", score=0)
    MemoryRanker().rank([record], query="How should I deploy ID-9472?")
    assert record.relevance_score == 0


def test_cache_round_trip_preserves_final_and_raw_scores():
    record = item(score=0.3)
    record.channel_ranks = {"semantic": 1, "lexical": 2}
    MemoryRanker().rank([record], query="ID-9472")
    restored = deserialize_memory_items(serialize_memory_items([record]))[0]
    assert restored.score == 0.3
    assert restored.ranking_score == record.ranking_score
    assert restored.channel_ranks == {"semantic": 1, "lexical": 2}


@pytest.mark.asyncio
async def test_keyword_hit_missing_from_vector_candidates_is_returned(monkeypatch):
    service, provider = _service(
        monkeypatch,
        payload={},
        config=_config(hybrid_search_enabled=True),
        existing_rows=[_registry_row(memory_id="hit")],
    )
    provider.available = True
    provider.search = AsyncMock(return_value=[])
    provider.get = AsyncMock(return_value=item(score=None))
    monkeypatch.setattr(MemoryCandidateIndex, "find", AsyncMock(return_value=["hit"]))
    results = await service.recall(
        MemorySearchRequest(
            user_id="user-1",
            agent_id="default",
            query="ID-9472",
            memory_levels=[MemoryLevel.USER],
            limit=1,
        )
    )
    assert [record.id for record in results] == ["hit"]
    assert results[0].ranking_score > 0
    assert results[0].channel_ranks == {"lexical": 1}
    assert provider.search.call_args.kwargs["top_k"] >= 30


@pytest.mark.asyncio
async def test_partial_channel_failure_keeps_success(monkeypatch):
    service, provider = _service(
        monkeypatch, payload={}, existing_rows=[_registry_row(memory_id="hit")]
    )
    provider.available = True
    provider.search = AsyncMock(side_effect=TimeoutError)
    provider.get = AsyncMock(return_value=item(score=None))
    monkeypatch.setattr(MemoryCandidateIndex, "find", AsyncMock(return_value=["hit"]))
    text, records, degraded = await service.recall_for_prompt(
        MemorySearchRequest(
            user_id="user-1",
            agent_id="default",
            query="ID-9472",
            memory_levels=[MemoryLevel.USER],
        )
    )
    assert degraded is True
    assert "ID-9472" in text
    assert [record.id for record in records] == ["hit"]


@pytest.mark.asyncio
async def test_disabled_and_unavailable_have_distinct_outcomes(monkeypatch):
    service, provider = _service(monkeypatch, payload={}, config=_config(enabled=False))
    request = MemorySearchRequest(user_id="user-1", agent_id="default", query="ID-9472")
    assert (await service.search(request)).status == "disabled"
    service.config = _config(enabled=True)
    provider.available = False
    assert (await service.search(request)).status == "unavailable"


@pytest.mark.asyncio
async def test_total_channel_failure_degrades_assistant(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    provider.available = True
    provider.search = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(MemoryCandidateIndex, "find", AsyncMock(return_value=[]))
    request = MemorySearchRequest(
        user_id="user-1", agent_id="default", query="ID-9472", memory_levels=[MemoryLevel.USER]
    )
    assert await service.recall_for_prompt(request) == ("", [], True)
    assert service.last_search_status == "unavailable"


@pytest.mark.asyncio
async def test_prompt_builder_does_not_rank_a_second_time():
    service = AsyncMock()
    relevant, irrelevant = item(), item("irrelevant", "I enjoy hiking.", 0)
    relevant.relevance_score = 0.8
    irrelevant.relevance_score = 0
    service.recall.return_value = [relevant, irrelevant]
    builder = MemoryContextBuilder(service, config=_config())
    with patch.object(MemoryRanker, "rank", side_effect=AssertionError("double ranking")) as rank:
        result = await builder.recall_ranked(
            MemorySearchRequest(user_id="user-1", agent_id="default", query="ID-9472"),
        )
    assert [record.id for record in result] == ["hit"]
    rank.assert_not_called()


def test_corrupt_cached_ranking_is_a_miss():
    payload = serialize_memory_items([item()])
    payload[0]["relevance_score"] = "invalid"
    assert deserialize_memory_items(payload) is None


@pytest.mark.asyncio
async def test_real_channel_deadline_preserves_other_scope_results(monkeypatch):
    service, provider = _service(
        monkeypatch,
        payload={},
        existing_rows=[_registry_row(memory_id="hit")],
    )
    provider.available = True

    async def search(**kwargs):
        if kwargs["memory_level"] == MemoryLevel.AGENT:
            await asyncio.Event().wait()
        return [item()]

    provider.search = search
    monkeypatch.setattr(search_module, "SEARCH_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(MemoryCandidateIndex, "find", AsyncMock(return_value=[]))
    result = await service.search(
        MemorySearchRequest(
            user_id="user-1",
            agent_id="default",
            query="ID-9472",
            memory_levels=[MemoryLevel.USER, MemoryLevel.AGENT],
        )
    )
    assert result.status == "partial"
    assert [record.id for record in result.items] == ["hit"]


@pytest.mark.asyncio
async def test_search_reads_share_configured_concurrency_budget():
    active = peak = 0
    release = asyncio.Event()
    both_started = asyncio.Event()

    async def read():
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        if active == 2:
            both_started.set()
        await release.wait()
        active -= 1

    tasks = [
        asyncio.create_task(search_module.provider_read(read, _config(max_concurrency=2)))
        for _ in range(6)
    ]
    await asyncio.wait_for(both_started.wait(), timeout=1)
    release.set()
    await asyncio.gather(*tasks)
    assert peak == 2
