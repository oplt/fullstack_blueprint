"""Locked OSS SDK with in-memory Qdrant and a mocked embedding HTTP transport."""

import json
import logging
from dataclasses import replace

import httpx
import pytest
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryLevel
from backend.modules.memory.provider import Mem0Client, close_memory_providers


@pytest.mark.asyncio
async def test_real_oss_add_filter_get_delete_and_close(monkeypatch, tmp_path, caplog):
    pytest.importorskip("qdrant_client")
    sdk = pytest.importorskip("mem0.memory.main")
    embeddings = pytest.importorskip("mem0.embeddings.openai")
    from backend.modules.memory import provider_adapters  # noqa: PLC0415 - optional SDK test

    # Keep SDK side effects inside this test's disposable store and avoid telemetry
    # or downloads. Every persistence operation still runs through the actual SDK.
    monkeypatch.setattr(sdk, "MEM0_TELEMETRY", False)
    monkeypatch.setattr(sdk, "capture_event", lambda *_a, **_k: None)
    from mem0.vector_stores.qdrant import Qdrant  # noqa: PLC0415 - optional SDK test

    monkeypatch.setattr(Qdrant, "_get_bm25_encoder", lambda _: None)
    for name in (
        "display_first_run_notice_async",
        "display_scale_threshold_notice_async",
        "display_decay_usage_notice_async",
    ):

        async def no_notice(*_args, **_kwargs):
            pass

        monkeypatch.setattr(sdk, name, no_notice)

    original_config = provider_adapters.oss_mem0_config
    monkeypatch.setattr(
        provider_adapters,
        "oss_mem0_config",
        lambda cfg: {**original_config(cfg), "history_db_path": str(tmp_path / "history.sqlite")},
    )
    calls = []

    def embed(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "data": [{"embedding": [1.0, 0.0, 0.0], "index": 0}],
                "model": "test-embedding",
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            },
        )

    openai_class = embeddings.OpenAI
    http = httpx.Client(transport=httpx.MockTransport(embed))
    monkeypatch.setattr(embeddings, "OpenAI", lambda **kw: openai_class(http_client=http, **kw))
    config = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        mem0_mode="oss",
        mem0_org_id="",
        mem0_project_id="",
        mem0_oss_llm_provider="openai",
        mem0_oss_llm_model="test-chat",
        mem0_oss_llm_api_key="chat-key",
        mem0_oss_embedder_provider="openai",
        mem0_oss_embedder_model="test-embedding",
        mem0_oss_embedder_api_key="embedding-key",
        mem0_oss_vector_store_provider="qdrant",
        mem0_oss_vector_store_config_json='{"path": ":memory:"}',
        mem0_oss_embedding_dimensions=3,
    )
    client = Mem0Client(config)
    caplog.set_level(logging.DEBUG, logger="mem0.memory.main")
    caplog.set_level(logging.DEBUG, logger="openai._base_client")
    messages = []

    class ApplicationLogCapture(logging.Handler):
        def emit(self, record):
            messages.append(record.getMessage())

    # Pytest also attaches capture handlers directly to non-propagating SDK
    # loggers. Verify what reaches the application's root handlers instead.
    handler = ApplicationLogCapture()
    logging.getLogger().addHandler(handler)
    scope = dict(
        memory_level=MemoryLevel.AGENT, user_id="u", agent_id="a", project_id=None, run_id=None
    )
    try:
        result = await client.add(content="Identical fact", metadata={}, **scope)
        memory_id = result["id"]
        assert (await client.get(memory_id)).content == "Identical fact"
        records = await client.get_all(top_k=10, **scope)
        assert [record.id for record in records] == [memory_id]
        assert await client.get_all(top_k=10, **{**scope, "user_id": "other"}) == []
        assert [record.id for record in await client.search(query="fact", top_k=10, **scope)] == [
            memory_id
        ]
        assert calls and all(
            "embedding" in json.loads(request.content)["model"] for request in calls
        )
        assert all(request.headers["authorization"] == "Bearer embedding-key" for request in calls)
        await client.delete(memory_id)
        assert await client.get(memory_id) is None
        await client.delete(memory_id)  # Idempotent absence.
    finally:
        await close_memory_providers()
        logging.getLogger().removeHandler(handler)
    assert http.is_closed
    assert all("Identical fact" not in message for message in messages)
