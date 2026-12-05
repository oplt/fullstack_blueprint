"""Exercise actual SQL against a disposable in-memory index."""

import importlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.modules.memory.candidate_index import MemoryCandidateIndex


@pytest.mark.asyncio
async def test_lookup_filters_scope_status_type_and_expiry_before_limit(monkeypatch):
    migration = importlib.import_module("backend.alembic.versions.0028_memory_candidate_keys")
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(
            sa.text("""CREATE TABLE memory_registry (
            id VARCHAR PRIMARY KEY, external_memory_id VARCHAR, user_id VARCHAR,
            memory_level VARCHAR, memory_type VARCHAR, agent_id VARCHAR, run_id VARCHAR,
            project_id VARCHAR, status VARCHAR, expires_at TIMESTAMP,
            consent_status VARCHAR, provider_instance_id VARCHAR)""")
        )
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        db = SimpleNamespace(execute=AsyncMock(side_effect=connection.execute))
        index = MemoryCandidateIndex(db)
        base = dict(
            user_id="u",
            memory_level="project",
            memory_type="fact",
            agent_id="a",
            run_id=None,
            project_id="p",
            status="active",
            expires_at=None,
            consent_status="explicit",
            provider_instance_id="test-instance",
        )
        for key, changes in {
            "valid": {},
            "other-project": {"project_id": "other"},
            "other-user": {"user_id": "other"},
            "pending": {"status": "pending_confirmation"},
            "expired": {"expires_at": datetime.now(UTC) - timedelta(days=1)},
            "wrong-type": {"memory_type": "event"},
        }.items():
            values = {**base, **changes, "id": key, "external_memory_id": key}
            registry = sa.Table("memory_registry", sa.MetaData(), autoload_with=connection)
            connection.execute(registry.insert(), values)
            await index.replace(key, user_id=values["user_id"], content="Project uses ID-9472.")
        ids = await index.find(
            user_id="u",
            level="project",
            memory_type="fact",
            agent_id="a",
            run_id=None,
            project_id="p",
            content="ID-9472",
            identity=None,
            limit=1,
            consent_required=False,
            provider_instance_id="test-instance",
        )
        assert ids == ["valid"]
        await index.remove("valid")
        assert (
            await index.find(
                user_id="u",
                level="project",
                memory_type="fact",
                agent_id="a",
                run_id=None,
                project_id="p",
                content="ID-9472",
                identity=None,
                limit=1,
                consent_required=False,
                provider_instance_id="test-instance",
            )
            == []
        )
        migration.downgrade()
        assert "memory_candidate_keys" not in sa.inspect(connection).get_table_names()


@pytest.mark.asyncio
async def test_subject_predicate_lookup_works_without_shared_words(monkeypatch):
    migration = importlib.import_module("backend.alembic.versions.0028_memory_candidate_keys")
    engine = sa.create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(
            sa.text("""CREATE TABLE memory_registry (
            id VARCHAR PRIMARY KEY, external_memory_id VARCHAR, user_id VARCHAR,
            memory_level VARCHAR, memory_type VARCHAR, agent_id VARCHAR, run_id VARCHAR,
            project_id VARCHAR, status VARCHAR, expires_at TIMESTAMP,
            consent_status VARCHAR, provider_instance_id VARCHAR)""")
        )
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        connection.execute(
            sa.text("""INSERT INTO memory_registry
            VALUES ('r', 'external', 'u', 'user', 'preference', 'a', NULL, NULL, 'active', NULL,
                    'explicit', 'test-instance')""")
        )
        db = SimpleNamespace(execute=AsyncMock(side_effect=connection.execute))
        index = MemoryCandidateIndex(db)
        identity = {"subject": "user", "predicate": "answer_length"}
        await index.replace("r", user_id="u", content="Kısa yanıtlar.", identity=identity)
        assert await index.find(
            user_id="u",
            level="user",
            memory_type="preference",
            agent_id="a",
            run_id=None,
            project_id=None,
            content="Brief responses.",
            identity=identity,
            limit=5,
            consent_required=False,
            provider_instance_id="test-instance",
        ) == ["external"]
        keys = (
            connection.execute(sa.text("SELECT lookup_key FROM memory_candidate_keys"))
            .scalars()
            .all()
        )
        assert keys and all(len(key) == 64 for key in keys)
