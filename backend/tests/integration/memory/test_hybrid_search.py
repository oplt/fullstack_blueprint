"""Controlled identifier-recall benchmark: real PostgreSQL, deterministic provider."""

import importlib
import json
import os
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
from backend.modules.memory.search import retrieve_channels
from backend.tests.unit.memory.test_service_flow import _config
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.mark.asyncio
async def test_identifier_recall_and_channel_latency_on_postgres(monkeypatch):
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
        async def search(self, **_kwargs):
            return [unrelated]

        async def get(self, key):
            return records[key]

    try:
        async with engine.begin() as connection:
            await connection.execute(
                sa.text("""CREATE TABLE memory_registry (
                id VARCHAR PRIMARY KEY, external_memory_id VARCHAR, user_id VARCHAR,
                memory_level VARCHAR, memory_type VARCHAR, agent_id VARCHAR, run_id VARCHAR,
                project_id VARCHAR, status VARCHAR, expires_at TIMESTAMPTZ,
                valid_from TIMESTAMPTZ)""")
            )

            def upgrade(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.upgrade()

            await connection.run_sync(upgrade)
            await connection.execute(
                sa.text("""INSERT INTO memory_registry
                VALUES (:id, :id, 'u', 'user', 'fact', 'a', NULL, NULL, 'active', NULL, NULL)"""),
                [{"id": key} for key in records],
            )
            async with AsyncSession(bind=connection) as session:
                index = MemoryCandidateIndex(session)
                for key, record in records.items():
                    await index.replace(key, user_id="u", content=record.content)
                baseline_hits = hybrid_hits = 0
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
                        Provider(), index, _config(), request, [MemoryLevel.USER]
                    )
                    ranked = MemoryRanker().rank(channels.items, query=request.query, limit=5)
                    duration_ms = (perf_counter() - started) * 1000
                    baseline = MemoryRanker().rank([unrelated], query=request.query, limit=5)
                    if number >= 2:  # two warm-up queries, then 20 measured cases
                        hybrid_hits += str(number) in [record.id for record in ranked]
                        baseline_hits += str(number) in [record.id for record in baseline]
                        elapsed.append(duration_ms)
                assert hybrid_hits == 20
                assert baseline_hits == 0
                print(  # noqa: T201 - emit this opt-in benchmark's measured report
                    json.dumps(
                        {
                            "fixture": "100 synthetic records, 20 measured identifier queries",
                            "vector_fixture_recall_at_5": baseline_hits / 20,
                            "hybrid_recall_at_5": hybrid_hits / 20,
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
