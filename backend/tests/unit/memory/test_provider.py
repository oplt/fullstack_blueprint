"""Contract tests for the degraded Mem0 adapter."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryLevel
from backend.modules.memory.provider import (
    Mem0Client,
    MemoryProviderUnavailableError,
    NullMem0Adapter,
    build_entity_filters,
)
from backend.modules.memory.provider_config import oss_mem0_config as _oss_mem0_config
from backend.modules.memory.provider_contract import _parse_memory_item


def test_agent_provider_filter_always_includes_user_and_app() -> None:
    filters = build_entity_filters(
        memory_level=MemoryLevel.AGENT,
        user_id="user-1",
        agent_id="agent-1",
        run_id=None,
        project_id=None,
        app_id="app-1",
    )
    assert filters == {
        "memory_level": "agent",
        "user_id": "user-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
    }


def test_session_provider_filter_includes_agent_and_project() -> None:
    filters = build_entity_filters(
        memory_level=MemoryLevel.SESSION,
        user_id="user-1",
        agent_id="agent-1",
        run_id="run-1",
        project_id="project-1",
        app_id="app-1",
    )
    assert filters == {
        "memory_level": "session",
        "user_id": "user-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "run_id": "run-1",
        "project_id": "project-1",
    }


@pytest.mark.parametrize("level", [MemoryLevel.SESSION, MemoryLevel.PROJECT])
def test_provider_filter_rejects_missing_scope(level: MemoryLevel) -> None:
    with pytest.raises(ValueError):
        build_entity_filters(
            memory_level=level,
            user_id="user-1",
            agent_id="agent-1",
            run_id=None,
            project_id=None,
            app_id="app-1",
        )


@pytest.mark.asyncio
async def test_delete_requires_initialized_provider_before_accepting_absence(monkeypatch):
    client = Mem0Client(MemoryConfig.from_settings())
    missing = MemoryProviderUnavailableError("not_found")
    adapter = AsyncMock()
    adapter.delete.side_effect = missing
    monkeypatch.setattr(client, "_build_adapter", AsyncMock(side_effect=[missing, adapter]))
    with pytest.raises(MemoryProviderUnavailableError, match="not_found"):
        await client.delete("memory-id")
    await client.delete("memory-id")
    adapter.delete.assert_awaited_once_with("memory-id")


@pytest.mark.asyncio
async def test_null_adapter_add_and_delete_fail_loudly() -> None:
    adapter = NullMem0Adapter("memory disabled or Mem0 not configured")

    with pytest.raises(MemoryProviderUnavailableError):
        await adapter.add(content="x", filters={}, metadata={})

    with pytest.raises(MemoryProviderUnavailableError):
        await adapter.delete("memory-id")


@pytest.mark.asyncio
async def test_null_adapter_reads_distinguish_unavailable_from_missing() -> None:
    adapter = NullMem0Adapter("memory disabled or Mem0 not configured")

    with pytest.raises(MemoryProviderUnavailableError):
        await adapter.search(query="x", filters={}, top_k=5)
    with pytest.raises(MemoryProviderUnavailableError):
        await adapter.get_all(filters={}, top_k=5)
    with pytest.raises(MemoryProviderUnavailableError):
        await adapter.get("memory-id")


def test_oss_mem0_config_explicitly_sets_local_models_and_vector_store() -> None:
    config = replace(
        MemoryConfig.from_settings(),
        mem0_oss_llm_provider="ollama",
        mem0_oss_llm_model="qwen3.5:4b",
        mem0_oss_embedder_provider="ollama",
        mem0_oss_embedder_model="qwen3-embedding:0.6b",
        mem0_oss_vector_store_provider="qdrant",
        mem0_oss_vector_store_config_json='{"host":"localhost","port":6333}',
    )
    resolved = _oss_mem0_config(config)
    assert resolved["llm"]["provider"] == "ollama"
    assert resolved["llm"]["config"]["model"] == "qwen3.5:4b"
    assert resolved["embedder"]["config"]["model"] == "qwen3-embedding:0.6b"
    assert resolved["vector_store"]["provider"] == "qdrant"
    assert resolved["vector_store"]["config"]["host"] == "localhost"
    assert resolved["vector_store"]["config"]["port"] == 6333
    assert resolved["vector_store"]["config"]["collection_name"]
    assert resolved["vector_store"]["config"]["embedding_model_dims"] == 1024


def test_oss_mem0_config_is_valid_for_installed_mem0() -> None:
    mem0_config_module = pytest.importorskip("mem0.configs.base")
    config = replace(
        MemoryConfig.from_settings(),
        mem0_oss_llm_model="qwen3.5:4b",
        mem0_oss_embedder_model="qwen3-embedding:0.6b",
        mem0_oss_vector_store_config_json='{"host":"localhost","port":6333}',
    )
    resolved = mem0_config_module.MemoryConfig(**_oss_mem0_config(config))
    assert resolved.embedder.config["embedding_dims"] == 1024
    assert resolved.vector_store.config.collection_name
    assert resolved.vector_store.config.embedding_model_dims == 1024


def test_invalid_provider_metadata_is_coerced_not_crashing() -> None:
    item = _parse_memory_item(
        {
            "id": "memory-1",
            "memory": "The user prefers FastAPI.",
            "metadata": {
                "memory_level": "unknown-level",
                "memory_type": "unknown-type",
                "user_id": "user-1",
            },
        }
    )

    assert item is not None
    assert item.metadata.memory_level.value == "user"
    assert item.metadata.memory_type.value == "semantic"


@pytest.mark.parametrize("score", ["invalid", float("nan"), float("inf"), True])
def test_invalid_provider_score_cannot_reach_api_json(score):
    item = _parse_memory_item({"id": "m", "memory": "A fact", "score": score})
    assert item.score is None
    assert item.score_kind == "opaque"


def test_provider_does_not_claim_unknown_score_is_cosine():
    item = _parse_memory_item({"id": "m", "memory": "A fact", "score": 0.3})
    assert item.score == 0.3
    assert item.score_kind == "opaque"
