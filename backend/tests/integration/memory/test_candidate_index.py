"""Opt-in PostgreSQL verification against an explicitly disposable database."""

import os

import pytest
import sqlalchemy as sa
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.models import MemoryCandidateKey
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine


@pytest.mark.asyncio
async def test_postgres_candidate_index_scope_and_cascade():
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Set MEMORY_INDEX_TEST_URL to a disposable empty PostgreSQL database")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                sa.text("""CREATE TABLE memory_registry (
                id VARCHAR PRIMARY KEY, external_memory_id VARCHAR, user_id VARCHAR,
                memory_level VARCHAR, memory_type VARCHAR, agent_id VARCHAR, run_id VARCHAR,
                project_id VARCHAR, status VARCHAR, expires_at TIMESTAMPTZ,
                consent_status VARCHAR, provider_instance_id VARCHAR)""")
            )

            await connection.run_sync(MemoryCandidateKey.__table__.create)
            await connection.execute(
                sa.text("""INSERT INTO memory_registry VALUES
                ('good', 'good', 'u', 'agent', 'fact', 'a', NULL, NULL, 'active', NULL,
                 'explicit', 'test-instance'),
                ('other-agent', 'other-agent', 'u', 'agent', 'fact', 'b',
                 NULL, NULL, 'active', NULL, 'explicit', 'test-instance'),
                ('other-user', 'other-user', 'v', 'agent', 'fact', 'a', NULL, NULL, 'active', NULL,
                 'explicit', 'test-instance'),
                ('pending', 'pending', 'u', 'agent', 'fact', 'a',
                 NULL, NULL, 'pending_confirmation', NULL, 'explicit', 'test-instance'),
                ('expired', 'expired', 'u', 'agent', 'fact', 'a',
                 NULL, NULL, 'active', now() - interval '1 day', 'explicit', 'test-instance'),
                ('implicit', 'implicit', 'u', 'agent', 'fact', 'a',
                 NULL, NULL, 'active', NULL, 'implicit', 'test-instance'),
                ('withdrawn', 'withdrawn', 'u', 'agent', 'fact', 'a',
                 NULL, NULL, 'active', NULL, 'withdrawn', 'test-instance'),
                ('other-provider', 'other-provider', 'u', 'agent', 'fact', 'a',
                 NULL, NULL, 'active', NULL, 'explicit', 'other-instance')
            """)
            )
            async with AsyncSession(bind=connection) as session:
                index = MemoryCandidateIndex(session)
                for registry_id in (
                    "good",
                    "other-agent",
                    "other-user",
                    "pending",
                    "expired",
                    "implicit",
                    "withdrawn",
                    "other-provider",
                ):
                    await index.replace(registry_id, user_id="u", content="Deploy ID-9472.")
                result = await index.find(
                    user_id="u",
                    level="agent",
                    memory_type="fact",
                    agent_id="a",
                    run_id=None,
                    project_id=None,
                    content="ID-9472",
                    identity=None,
                    limit=5,
                    consent_required=True,
                    provider_instance_id="test-instance",
                )
                assert result == ["good"]
                await session.execute(sa.text("DELETE FROM memory_registry WHERE id = 'good'"))
                assert (
                    await session.execute(
                        sa.text(
                            "SELECT count(*) FROM memory_candidate_keys WHERE registry_id = 'good'"
                        )
                    )
                ).scalar_one() == 0

            await connection.run_sync(MemoryCandidateKey.__table__.drop)
            await connection.execute(sa.text("DROP TABLE memory_registry"))
    finally:
        await engine.dispose()
