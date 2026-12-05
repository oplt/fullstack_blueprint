"""Controlled identifier-recall benchmark: real PostgreSQL, deterministic provider."""

import importlib
import json
import os
import platform
from statistics import quantiles
from time import perf_counter

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.domain import (
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemorySearchRequest,
    MemoryType,
)
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.retrieval import MemoryContextBuilder
from backend.modules.memory.search import retrieve_channels
from backend.tests.evaluations.rag.metrics import recall_at_k
from backend.tests.unit.memory.test_service_flow import _config
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.mark.asyncio
async def test_identifier_recall_and_channel_latency_on_postgres(  # noqa: C901, PLR0915
    monkeypatch,
):
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Set MEMORY_INDEX_TEST_URL to a disposable empty PostgreSQL database")
    engine = create_async_engine(url)
    migration = importlib.import_module("backend.alembic.versions.0028_memory_candidate_keys")
    records = {
        str(number): MemoryItem(
            id=str(number),
            content=f"Deploy component ID-9472-{number:02d} using PostgreSQL.",
            metadata=MemoryMetadata(
                memory_level=MemoryLevel.USER,
                memory_type=MemoryType.FACT,
                user_id="u",
                agent_id="a",
            ),
        )
        for number in range(100)
    }
    unrelated = MemoryItem(
        id="vector",
        content="The user enjoys hiking.",
        score=0.01,
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER, memory_type=MemoryType.FACT, user_id="u", agent_id="a"
        ),
    )

    class Provider:
        instance_id = "test-instance"

        async def search(self, **_kwargs):
            return [unrelated]

        async def get(self, key):
            return records[key]

    class DegradedProvider(Provider):
        async def search(self, **_kwargs):
            raise RuntimeError("semantic provider unavailable")

    try:
        async with engine.begin() as connection:
            await connection.execute(
                sa.text("""CREATE TABLE memory_registry (
                id VARCHAR PRIMARY KEY, external_memory_id VARCHAR, user_id VARCHAR,
                memory_level VARCHAR, memory_type VARCHAR, agent_id VARCHAR, run_id VARCHAR,
                project_id VARCHAR, status VARCHAR, expires_at TIMESTAMPTZ,
                valid_from TIMESTAMPTZ, consent_status VARCHAR, provider_instance_id VARCHAR)""")
            )

            def upgrade(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.upgrade()

            await connection.run_sync(upgrade)
            await connection.execute(
                sa.text("""INSERT INTO memory_registry
                VALUES (:id, :id, :user_id, 'user', 'fact', 'a', NULL, NULL, 'active', NULL,
                        NULL, 'explicit', 'test-instance')"""),
                [{"id": key, "user_id": "u"} for key in records]
                + [{"id": "foreign-owner", "user_id": "other"}],
            )
            async with AsyncSession(bind=connection) as session:
                index = MemoryCandidateIndex(session)
                for key, record in records.items():
                    await index.replace(key, user_id="u", content=record.content)
                await index.replace(
                    "foreign-owner",
                    user_id="other",
                    content="Deploy component ID-9472-00 using PostgreSQL.",
                )
                config = _config()
                builder = MemoryContextBuilder(None, config=config)  # type: ignore[arg-type]
                baseline_hits = hybrid_hits = candidate_hits = prompt_hits = 0
                elapsed = []
                for number in range(22):
                    request = MemorySearchRequest(
                        user_id="u",
                        agent_id="a",
                        query=f"How do I deploy ID-9472-{number:02d}?",
                        limit=5,
                        memory_levels=[MemoryLevel.USER],
                    )
                    started = perf_counter()
                    channels = await retrieve_channels(
                        Provider(), index, config, request, [MemoryLevel.USER]
                    )
                    ranked = MemoryRanker().rank(channels.items, query=request.query, limit=5)
                    for record in ranked:
                        record.registry_id = record.id
                    prompt_ids = list(builder.select_context_block(ranked).included_ids)
                    duration_ms = (perf_counter() - started) * 1000
                    baseline = MemoryRanker().rank([unrelated], query=request.query, limit=5)
                    if number >= 2:  # two warm-up queries, then 20 measured cases
                        relevant = {str(number)}
                        candidate_ids = [record.id for record in channels.items]
                        hybrid_ids = [record.id for record in ranked]
                        candidate_hits += recall_at_k(candidate_ids, relevant, 5)
                        hybrid_hits += recall_at_k(hybrid_ids, relevant, 5)
                        prompt_hits += recall_at_k(prompt_ids, relevant, 10)
                        baseline_hits += recall_at_k(
                            [record.id for record in baseline], relevant, 5
                        )
                        assert "foreign-owner" not in candidate_ids + prompt_ids
                        elapsed.append(duration_ms)
                assert candidate_hits == 20
                assert hybrid_hits == 20
                assert prompt_hits == 20
                assert baseline_hits == 0
                degraded = await retrieve_channels(
                    DegradedProvider(), index, config, request, [MemoryLevel.USER]
                )
                degraded_ids = [
                    record.id
                    for record in MemoryRanker().rank(degraded.items, query=request.query, limit=5)
                ]
                assert degraded.partial is True
                assert str(21) in degraded_ids
                print(  # noqa: T201 - emit this opt-in benchmark's measured report
                    json.dumps(
                        {
                            "fixture": "100 synthetic records, 20 measured identifier queries",
                            "corpus_records": len(records),
                            "measured_queries": 20,
                            "platform": f"{platform.system()} {platform.machine()}",
                            "vector_fixture_recall_at_5": baseline_hits / 20,
                            "candidate_recall_at_5": candidate_hits / 20,
                            "hybrid_recall_at_5": hybrid_hits / 20,
                            "prompt_recall_at_10": prompt_hits / 20,
                            "provider_degraded_prompt_recall": str(21) in degraded_ids,
                            "cross_owner_leakage": 0,
                            "hybrid_search_and_rank_p50_ms": round(
                                sorted(elapsed)[len(elapsed) // 2], 3
                            ),
                            "hybrid_search_and_rank_p95_ms": round(
                                quantiles(elapsed, n=20, method="inclusive")[-1], 3
                            ),
                        }
                    )
                )

            def downgrade(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.downgrade()

            await connection.run_sync(downgrade)
            await connection.execute(sa.text("DROP TABLE memory_registry"))
    finally:
        await engine.dispose()
