"""Contract tests for the degraded Mem0 adapter."""

from __future__ import annotations

from dataclasses import replace

import pytest
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.provider import (
    MemoryProviderUnavailableError,
    NullMem0Adapter,
    _oss_mem0_config,
    _parse_memory_item,
)


@pytest.mark.asyncio
async def test_null_adapter_add_and_delete_fail_loudly() -> None:
    adapter = NullMem0Adapter("memory disabled or Mem0 not configured")

    with pytest.raises(MemoryProviderUnavailableError):
        await adapter.add(content="x", filters={}, metadata={})

    with pytest.raises(MemoryProviderUnavailableError):
        await adapter.delete("memory-id")


@pytest.mark.asyncio
async def test_null_adapter_reads_degrade_to_empty() -> None:
    adapter = NullMem0Adapter("memory disabled or Mem0 not configured")

    assert await adapter.search(query="x", filters={}, top_k=5) == []
    assert await adapter.get_all(filters={}, top_k=5) == []
    assert await adapter.get("memory-id") is None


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
