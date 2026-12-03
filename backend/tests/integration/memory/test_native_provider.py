"""Opt-in native memory migration and scoped retrieval on disposable PostgreSQL."""

import importlib
import os
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from backend.core.processing_policy import PolicyViolation, ProcessingPolicy
from backend.modules.memory import vector_store as native_module
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.models import (
    MemoryCandidateKey,
    MemoryEntity,
    MemoryEntityAlias,
    MemoryEntityLink,
    MemoryRegistry,
    NativeMemoryContent,
    NativeMemoryEmbedding,
)
from backend.modules.memory.native_import import NativeMemoryImporter
from backend.modules.memory.native_reindex import NativeMemoryReindexer
from backend.modules.memory.provider_contract import MemoryProviderUnavailableError
from backend.modules.memory.service import MemoryService
from backend.modules.memory.vector_store import NativeMemoryProvider, native_embedding_identity
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class FakeEmbeddings:
    def __init__(self):
        self.spec = SimpleNamespace(
            provider="ollama", dimensions=3, key="native-test", distance_metric="cosine"
        )

    async def embed_texts(self, texts, *, role):  # noqa: ARG002 - test adapter contract
        return [[1.0, 0.0, 0.0] for _ in texts]

    async def embed_query(self, query):  # noqa: ARG002 - test adapter contract
        return [1.0, 0.0, 0.0]


def _row(registry_id: str, user_id: str, content: str) -> MemoryRegistry:
    return MemoryRegistry(
        id=registry_id,
        external_memory_id=f"native:{registry_id}",
        user_id=user_id,
        agent_id="default",
        memory_level="user",
        memory_type="fact",
        status="active",
        version=1,
        content_hash=memory_content_hash(content),
        consent_status="explicit",
        entities_json="[]",
    )


@pytest.mark.asyncio
async def test_native_migration_scope_version_and_rollback(monkeypatch):  # noqa: PLR0915 - full migration lifecycle
    url = os.environ.get("MEMORY_INDEX_TEST_URL")
    if not url:
        pytest.skip("Set MEMORY_INDEX_TEST_URL to a disposable empty PostgreSQL database")
    migration = importlib.import_module("backend.alembic.versions.0031_native_memory")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
            await connection.execute(sa.text("CREATE TABLE users (id VARCHAR PRIMARY KEY)"))
            await connection.run_sync(MemoryRegistry.__table__.create)
            await connection.execute(sa.text("DROP INDEX ix_memory_registry_native_scope"))
            await connection.execute(sa.text("DROP INDEX ix_memory_registry_legacy_visible"))

            def upgrade(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.upgrade()

            await connection.run_sync(upgrade)
            await connection.run_sync(MemoryCandidateKey.__table__.create)
            for table in (
                MemoryEntity.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntityLink.__table__,
            ):
                await connection.run_sync(table.create)
        config = replace(MemoryConfig.from_settings(), enabled=True, provider="postgres")
        monkeypatch.setattr(native_module, "EmbeddingService", FakeEmbeddings)
        monkeypatch.setattr(
            "backend.modules.memory.service.invalidate_memory_search_cache", AsyncMock()
        )
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await session.execute(sa.text("INSERT INTO users (id) VALUES ('service-user')"))
            await session.commit()
            service = MemoryService(
                session, replace(config, write_enabled=True, audit_enabled=False)
            )
            written = await service.remember(
                user_id="service-user",
                agent_id="default",
                content="The user prefers concise answers.",
                memory_level="user",
                memory_type="fact",
                skip_policy=True,
                deduplicate=False,
            )
            assert written.accepted and written.memory_id.startswith("native:")
            assert (
                await service.get_memory(user_id="service-user", memory_id=written.memory_id)
            ).content
            corrected = await service.correct(
                user_id="service-user",
                memory_id=written.memory_id,
                content="The user now prefers detailed answers.",
                reason="Explicit correction",
                expected_version=1,
            )
            assert corrected.accepted
            assert await service.mem0.get(written.memory_id) is not None
            versions = await service.get_memory_versions(
                user_id="service-user", memory_id=corrected.memory_id
            )
            assert [item.metadata.version for item in versions] == [2, 1]
            assert [item.content for item in versions] == [
                "The user now prefers detailed answers.",
                "The user prefers concise answers.",
            ]
            await service.forget(
                user_id="service-user", memory_id=corrected.memory_id, reason="test"
            )
            assert await service.mem0.get(written.memory_id) is None
            assert await service.mem0.get(corrected.memory_id) is None
        async with AsyncSession(engine, expire_on_commit=False) as session:
            provider = NativeMemoryProvider(session, config)
            provider.embeddings = FakeEmbeddings()
            provider.spec = FakeEmbeddings().spec
            provider.embedding_identity = native_embedding_identity(provider.spec)
            await session.execute(sa.text("INSERT INTO users (id) VALUES ('u1'), ('u2')"))
            own, other = _row("one", "u1", "Deploy ID-9472"), _row("two", "u2", "Deploy ID-9472")
            session.add_all([own, other])
            await session.flush()
            await provider.persist(own, "Deploy ID-9472", [0.8, 0.2, 0.0], identity=None)
            await provider.persist(other, "Deploy ID-9472", [1.0, 0.0, 0.0], identity=None)
            await session.commit()

            filters = {"memory_level": "user", "user_id": "u1"}
            semantic = await provider.search_scoped(query="deploy", filters=filters, top_k=1)
            lexical = await provider.lexical_search(query="ID-9472", filters=filters, top_k=1)
            assert [item.id for item in semantic] == ["native:one"]
            assert [item.id for item in lexical] == ["native:one"]
            assert await provider.get("native:one") is not None
            assert [
                item.id for item in await provider.get_all_scoped(filters=filters, top_k=1)
            ] == ["native:one"]
            with monkeypatch.context() as local:
                local.setattr(native_module, "current_policy", lambda: ProcessingPolicy.LOCAL_ONLY)
                provider.spec.provider = "openai"
                assert await provider.get("native:one") is not None
                with pytest.raises(PolicyViolation):
                    await provider.search_scoped(query="deploy", filters=filters, top_k=1)
                assert await provider.lexical_search(query="ID-9472", filters=filters, top_k=1)
            provider.spec.provider = "ollama"

            provider.embedding_identity = "different-model"
            with pytest.raises(MemoryProviderUnavailableError, match="embedding_reindex_required"):
                await provider.search_scoped(query="deploy", filters=filters, top_k=1)
            assert [
                item.id
                for item in await provider.lexical_search(query="ID-9472", filters=filters, top_k=1)
            ] == ["native:one"]
            provider.embedding_identity = native_embedding_identity(provider.spec)

            class NewEmbeddings(FakeEmbeddings):
                def __init__(self):
                    super().__init__()
                    self.spec.key = "native-test-v2"

            monkeypatch.setattr(native_module, "EmbeddingService", NewEmbeddings)
            reindexer = NativeMemoryReindexer(
                async_sessionmaker(engine, expire_on_commit=False), config
            )
            report = await reindexer.run()
            assert report.ready == 2 and report.indexed == 0
            report = await reindexer.run(apply=True)
            assert report.indexed == 2
            upgraded = NativeMemoryProvider(session, config)
            assert [
                item.id
                for item in await upgraded.search_scoped(query="deploy", filters=filters, top_k=1)
            ] == ["native:one"]
            monkeypatch.setattr(native_module, "EmbeddingService", FakeEmbeddings)
            await provider.delete("native:one")
            await provider.delete("native:two")
            await session.commit()
            assert await provider.get("native:one") is None

        monkeypatch.setattr(native_module, "EmbeddingService", FakeEmbeddings)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session:
            legacy = _row("legacy", "u1", "Legacy note")
            legacy.external_memory_id = "mem0-legacy"
            session.add(legacy)
            await session.commit()
            with pytest.raises(MemoryProviderUnavailableError, match="legacy_import_required"):
                await NativeMemoryProvider(session, config).ensure_compatible()
        importer = NativeMemoryImporter(sessions, config)
        importer.source = SimpleNamespace(
            instance_id="old-provider",
            get=AsyncMock(return_value=SimpleNamespace(id="mem0-legacy", content="Legacy note")),
        )
        dry_run = await importer.run()
        assert dry_run.checked == dry_run.ready == 1
        assert dry_run.imported == 0
        assert (await importer.run(apply=True)).imported == 1
        async with sessions() as session:
            await NativeMemoryProvider(session, config).ensure_compatible()
            row = await session.get(MemoryRegistry, "legacy")
            assert row.external_memory_id == "native:legacy"
            imported = await NativeMemoryProvider(session, config).get("native:legacy")
            assert imported is not None and imported.content == "Legacy note"
        assert await importer.rollback() == 1
        async with sessions() as session:
            row = await session.get(MemoryRegistry, "legacy")
            assert row.external_memory_id == "mem0-legacy"
        async with sessions() as session:
            transient = _row("rolled-back", "u1", "Rollback fact")
            session.add(transient)
            await session.flush()
            native = NativeMemoryProvider(session, config)
            await native.persist(transient, "Rollback fact", [1.0, 0.0, 0.0], identity=None)
            await session.rollback()
        async with sessions() as session:
            assert await session.get(MemoryRegistry, "rolled-back") is None
            assert await session.get(NativeMemoryContent, "rolled-back") is None

            session.add(
                NativeMemoryEmbedding(
                    registry_id="legacy",
                    version=1,
                    embedding_identity="wrong-dimensions",
                    dimensions=4,
                    embedding=[1.0, 0.0, 0.0],
                    content_hash=memory_content_hash("Legacy note"),
                )
            )
            with pytest.raises(sa.exc.DBAPIError):
                await session.flush()
            await session.rollback()

        async with engine.begin() as connection:

            def downgrade(sync_connection):
                monkeypatch.setattr(
                    migration, "op", Operations(MigrationContext.configure(sync_connection))
                )
                migration.downgrade()
                assert "native_memory_content" not in sa.inspect(sync_connection).get_table_names()

            await connection.run_sync(downgrade)
            for table in (
                MemoryEntityLink.__table__,
                MemoryEntityAlias.__table__,
                MemoryEntity.__table__,
            ):
                await connection.run_sync(table.drop)
            await connection.run_sync(MemoryCandidateKey.__table__.drop)
            await connection.execute(sa.text("DROP TABLE memory_registry"))
            await connection.execute(sa.text("DROP TABLE users"))
    finally:
        await engine.dispose()
