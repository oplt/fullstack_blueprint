"""Independent retrieval, score contracts and graceful partial outcomes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from backend.core.processing_policy import PolicyViolation, ProcessingPolicy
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


class _NestedSavepoint:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *_exc):
        return False


def _native_provider(*, semantic, lexical, embedding=None):
    return SimpleNamespace(
        db=SimpleNamespace(begin_nested=_NestedSavepoint),
        ensure_compatible=AsyncMock(),
        prepare_query_embedding=AsyncMock(return_value=embedding or [1.0, 0.0, 0.0]),
        search_scoped_detailed=AsyncMock(side_effect=semantic),
        lexical_search=AsyncMock(side_effect=lexical),
    )


@pytest.mark.asyncio
async def test_native_channels_embeds_query_once_across_levels():
    provider = _native_provider(
        semantic=lambda **_kwargs: ([], False),
        lexical=lambda **_kwargs: [],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER, MemoryLevel.AGENT],
    )

    await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER, MemoryLevel.AGENT],
        10,
    )

    provider.prepare_query_embedding.assert_awaited_once_with("FastAPI")
    assert provider.search_scoped_detailed.await_count == 2


@pytest.mark.asyncio
async def test_native_semantic_error_keeps_lexical_channel_recoverable():
    calls = {"semantic": 0}

    def semantic(**_kwargs):
        calls["semantic"] += 1
        if calls["semantic"] == 1:
            raise RuntimeError("statement failed")
        return [], False

    provider = _native_provider(
        semantic=semantic,
        lexical=lambda **_kwargs: [item(key="lexical")],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER],
        10,
    )

    assert channels.partial is True
    assert [record.id for record in channels.items] == ["lexical"]
    provider.lexical_search.assert_awaited_once()


@pytest.mark.asyncio
async def test_native_embedding_policy_denial_still_allows_lexical():
    provider = _native_provider(
        semantic=lambda **_kwargs: ([], False),
        lexical=lambda **_kwargs: [item(key="lexical")],
    )
    provider.prepare_query_embedding = AsyncMock(
        side_effect=PolicyViolation("remote embeddings", ProcessingPolicy.LOCAL_ONLY)
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER],
        10,
    )

    assert channels.partial is True
    assert [record.id for record in channels.items] == ["lexical"]
    provider.search_scoped_detailed.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_stale_rows_with_fresh_results_not_partial():
    """One stale row must not drop fresh semantic results from the channel."""

    def semantic(**_kwargs):
        return [item(key="fresh")], True  # stale exists but fresh results returned

    provider = _native_provider(
        semantic=semantic,
        lexical=lambda **_kwargs: [],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER],
        10,
    )

    assert channels.partial is False
    assert [record.id for record in channels.items] == ["fresh"]
    provider.prepare_query_embedding.assert_awaited_once_with("FastAPI")


@pytest.mark.asyncio
async def test_native_all_stale_rows_partial():
    """When every row in a level is stale, the level is partial."""

    def semantic(**_kwargs):
        return [], True  # stale and no fresh results

    provider = _native_provider(
        semantic=semantic,
        lexical=lambda **_kwargs: [],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER],
        10,
    )

    assert channels.partial is True
    assert channels.items == []


@pytest.mark.asyncio
async def test_native_stale_one_level_does_not_drop_other_level():
    """Stale rows in one level must not mark another fresh level partial."""
    calls = {"n": 0}

    def semantic(**_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return [item(key="level-one")], True  # stale but fresh results
        return [item(key="level-two")], False  # clean

    provider = _native_provider(
        semantic=semantic,
        lexical=lambda **_kwargs: [],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER, MemoryLevel.AGENT],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER, MemoryLevel.AGENT],
        10,
    )

    assert channels.partial is False
    assert {record.id for record in channels.items} == {"level-one", "level-two"}
    provider.prepare_query_embedding.assert_awaited_once_with("FastAPI")


@pytest.mark.asyncio
async def test_remote_lexical_session_scope_passes_agent_and_project():
    class _Provider:
        instance_id = "test-instance"

        async def search(self, **_kwargs):
            return []

    index = AsyncMock()
    index.find = AsyncMock(return_value=[])
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="agent-a",
        query="ID-9472",
        run_id="run-1",
        project_id="project-1",
        memory_levels=[MemoryLevel.SESSION],
    )

    await search_module.retrieve_channels(
        _Provider(),
        index,
        _config(hybrid_search_enabled=True, consent_required=True),
        request,
        [MemoryLevel.SESSION],
    )

    kwargs = index.find.await_args.kwargs
    assert kwargs["agent_id"] == "agent-a"
    assert kwargs["run_id"] == "run-1"
    assert kwargs["project_id"] == "project-1"
    assert kwargs["consent_required"] is True
    assert kwargs["provider_instance_id"] == "test-instance"


@pytest.mark.asyncio
async def test_remote_episodic_search_without_run_uses_scoped_index_only():
    class _Provider:
        instance_id = "test-instance"
        search = AsyncMock(return_value=[])
        get = AsyncMock(return_value=item("global-event"))

    provider = _Provider()
    index = AsyncMock()
    index.find = AsyncMock(return_value=["global-event"])
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="agent-a",
        query="event",
        memory_levels=[MemoryLevel.EPISODIC],
    )

    channels = await search_module.retrieve_channels(
        provider, index, _config(hybrid_search_enabled=True), request, [MemoryLevel.EPISODIC]
    )

    provider.search.assert_not_awaited()
    assert [record.id for record in channels.items] == ["global-event"]
    assert channels.partial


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
    assert results[0].channel_ranks == {"lexical:user": 1}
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
async def test_lexical_hydration_is_bounded_by_concurrency():
    active = 0
    max_active = 0

    async def get(memory_id):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return item(memory_id)

    provider = SimpleNamespace(get=get)
    hydrated = await search_module._hydrate_lexical(
        provider,
        _config(max_concurrency=2),
        [f"lexical-{number}" for number in range(6)],
    )

    assert len(hydrated) == 6
    assert max_active <= 2


@pytest.mark.asyncio
async def test_lexical_hydration_has_a_fair_overall_deadline(monkeypatch):
    monkeypatch.setattr(search_module, "SEARCH_TIMEOUT_SECONDS", 0.01)

    async def get(memory_id):
        await asyncio.sleep(1)
        return item(memory_id)

    provider = SimpleNamespace(get=get)
    hydrated = await search_module._hydrate_lexical(
        provider,
        _config(max_concurrency=2),
        ["one", "two", "three"],
    )

    assert hydrated == {}


@pytest.mark.asyncio
async def test_prompt_builder_overfetches_before_relevance_truncation():
    service = AsyncMock()
    noisy = []
    for number in range(5):
        record = item(f"noise-{number}", "Unrelated hiking note.", 0)
        record.relevance_score = 0
        noisy.append(record)
    hit = item("hit", "FastAPI deployment guide.", 0.8)
    hit.relevance_score = 0.8
    service.recall.return_value = [*noisy, hit]
    builder = MemoryContextBuilder(service, config=_config(top_k=10))

    result = await builder.recall_ranked(
        MemorySearchRequest(user_id="user-1", agent_id="default", query="FastAPI", limit=1)
    )

    assert [record.id for record in result] == ["hit"]
    assert service.recall.await_args.args[0].limit == 3


@pytest.mark.asyncio
async def test_remote_lexical_rank_is_per_level_not_global():
    user_hit = item("user-hit", "Deploy FastAPI.", None)
    agent_hit = item("agent-hit", "Deploy FastAPI.", None)
    provider = SimpleNamespace(
        instance_id="test-instance",
        search=AsyncMock(return_value=[]),
        get=AsyncMock(side_effect=lambda key: {"user-hit": user_hit, "agent-hit": agent_hit}[key]),
    )
    index = AsyncMock()
    index.find = AsyncMock(side_effect=[["user-hit"], ["agent-hit"]])
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER, MemoryLevel.AGENT],
    )

    channels = await search_module.retrieve_channels(
        provider,
        index,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER, MemoryLevel.AGENT],
    )

    ranks = {record.id: record.channel_ranks for record in channels.items}
    assert ranks["user-hit"]["lexical:user"] == 1
    assert ranks["agent-hit"]["lexical:agent"] == 1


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


@pytest.mark.asyncio
async def test_provider_timeout_starts_after_semaphore_admission(monkeypatch):
    monkeypatch.setattr(search_module, "SEARCH_TIMEOUT_SECONDS", 0.2)
    release = asyncio.Event()

    async def blocked_read():
        await release.wait()
        return "ok"

    first = asyncio.create_task(
        search_module.provider_read(blocked_read, _config(max_concurrency=1))
    )
    await asyncio.sleep(0)
    queued = asyncio.create_task(
        search_module.provider_read(
            lambda: asyncio.sleep(0, result="ok"),
            _config(max_concurrency=1),
        )
    )

    await asyncio.sleep(0.08)
    assert not queued.done()

    release.set()
    assert await asyncio.gather(first, queued) == ["ok", "ok"]


@pytest.mark.asyncio
async def test_native_opaque_paraphrase_fails_closed_for_prompt():
    """Semantic paraphrase with opaque score and zero word overlap keeps
    search UI presence but no calibrated relevance (ranked later)."""

    def semantic(**_kwargs):
        paraphrase = item(key="para", content="brief replies are best", score=0.9)
        paraphrase.score_kind = "opaque"
        return [paraphrase], False

    provider = _native_provider(
        semantic=semantic,
        lexical=lambda **_kwargs: [],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="How should I deploy FastAPI?",
        memory_levels=[MemoryLevel.USER],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER],
        10,
    )

    assert len(channels.items) == 1
    assert channels.items[0].id == "para"
    assert channels.items[0].score_kind == "opaque"
    assert channels.items[0].score == 0.9
    # Retained in search UI; opaque score is a rank, not calibrated relevance.
    assert "semantic:user" in channels.items[0].channel_ranks
    # Ranker later leaves relevance at 0 for zero lexical/entity overlap.
    ranked = MemoryRanker().rank(channels.items, query="How should I deploy FastAPI?")
    assert ranked[0].relevance_score == 0.0
    assert ranked[0].metadata.provenance["relevance_status"] == "unavailable"


@pytest.mark.asyncio
async def test_native_unrelated_opaque_score_no_relevance():
    """High opaque score on unrelated content must not produce relevance."""

    def semantic(**_kwargs):
        unrelated = item(key="unrelated", content="I enjoy hiking.", score=0.99)
        unrelated.score_kind = "opaque"
        return [unrelated], False

    provider = _native_provider(
        semantic=semantic,
        lexical=lambda **_kwargs: [],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI deployment",
        memory_levels=[MemoryLevel.USER],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER],
        10,
    )

    assert len(channels.items) == 1
    ranked = MemoryRanker().rank(channels.items, query="FastAPI deployment")
    assert ranked[0].relevance_score == 0.0
    assert ranked[0].metadata.provenance["relevance_status"] == "unavailable"


@pytest.mark.asyncio
async def test_native_channel_ranks_are_level_scoped():
    """Semantic ranks from different levels use separate channel names so
    fusion treats each scope independently."""
    calls = {"n": 0}

    def semantic(**_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return [item(key="shared", content="FastAPI deploy", score=0.8)], False
        return [item(key="shared", content="FastAPI deploy", score=0.8)], False

    provider = _native_provider(
        semantic=semantic,
        lexical=lambda **_kwargs: [],
    )
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        memory_levels=[MemoryLevel.USER, MemoryLevel.AGENT],
    )

    channels = await search_module._native_channels(
        provider,
        _config(hybrid_search_enabled=True),
        request,
        [MemoryLevel.USER, MemoryLevel.AGENT],
        10,
    )

    assert len(channels.items) == 1
    ranks = channels.items[0].channel_ranks
    assert "semantic:user" in ranks
    assert "semantic:agent" in ranks
    assert ranks["semantic:user"] == 1
    assert ranks["semantic:agent"] == 1
