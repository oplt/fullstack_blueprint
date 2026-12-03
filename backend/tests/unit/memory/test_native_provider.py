from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from backend.core.processing_policy import PolicyViolation, ProcessingPolicy
from backend.modules.memory.config import MemoryConfig, validate_memory_config
from backend.modules.memory.domain import MemorySearchRequest, MemorySearchStatus
from backend.modules.memory.provider_contract import MemoryProviderUnavailableError
from backend.modules.memory.service import MemoryService
from backend.modules.memory.vector_store import NativeMemoryProvider


def test_native_selection_uses_existing_rag_embedding_configuration() -> None:
    config = replace(MemoryConfig.from_settings(), enabled=True, provider="postgres")
    validate_memory_config(config)
    assert config.provider_kind == "postgres"
    assert config.mem0_configured


@pytest.mark.asyncio
async def test_explicit_disabled_provider_returns_disabled_status() -> None:
    config = replace(MemoryConfig.from_settings(), enabled=True, provider="disabled")
    service = object.__new__(MemoryService)
    service.config = config
    service.mem0 = SimpleNamespace(available=False)
    outcome = await service.search(
        MemorySearchRequest(user_id="owner", agent_id="default", query="fact")
    )
    assert outcome.status == MemorySearchStatus.DISABLED


@pytest.mark.asyncio
async def test_local_only_blocks_remote_embedding_before_memory_write(monkeypatch) -> None:
    config = replace(MemoryConfig.from_settings(), enabled=True, provider="postgres")
    provider = NativeMemoryProvider(AsyncMock(), config)
    provider.spec = SimpleNamespace(provider="openai")
    monkeypatch.setattr(
        "backend.modules.memory.vector_store.current_policy", lambda: ProcessingPolicy.LOCAL_ONLY
    )

    with pytest.raises(PolicyViolation):
        await provider.prepare_embedding("Private memory")


@pytest.mark.asyncio
async def test_semantic_search_rejects_partially_reindexed_scope(monkeypatch) -> None:
    config = replace(MemoryConfig.from_settings(), enabled=True, provider="postgres")
    db = AsyncMock()
    db.execute.return_value = MagicMock()
    db.execute.return_value.all.return_value = [
        (
            SimpleNamespace(
                external_memory_id="native:one",
                memory_level="user",
                memory_type="fact",
                user_id="u",
                agent_id="a",
            ),
            "first",
            0.1,
        )
    ]
    db.scalar.return_value = "native:stale"
    provider = NativeMemoryProvider(db, config)
    provider.embeddings = SimpleNamespace(embed_query=AsyncMock(return_value=[1.0, 0.0, 0.0]))
    provider.spec = SimpleNamespace(provider="ollama", dimensions=3)
    provider.embedding_identity = "new-model"
    provider._compatible = True
    monkeypatch.setattr(NativeMemoryProvider, "_item", lambda *args: args)

    with pytest.raises(MemoryProviderUnavailableError, match="embedding_reindex_required"):
        await provider.search_scoped(
            query="first", filters={"memory_level": "user", "user_id": "u"}, top_k=5
        )
    provider.embeddings.embed_query.assert_not_awaited()
