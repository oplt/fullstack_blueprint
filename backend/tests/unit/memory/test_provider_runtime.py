"""Provider lifecycle and bounded calls, without external services."""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from backend.core.config import settings
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.provider import (
    Mem0Client,
    MemoryProviderUnavailableError,
    NullMem0Adapter,
    close_memory_providers,
)


@pytest_asyncio.fixture(autouse=True)
async def close_runtime():
    yield
    await close_memory_providers()


@pytest.mark.asyncio
async def test_client_construction_is_lazy_and_disabled_get_is_not_missing(monkeypatch):
    # A constructor must never import/initialize the optional SDK on the request loop.
    monkeypatch.setattr(Mem0Client, "_build_adapter", lambda _: pytest.fail("eager SDK init"))
    client = Mem0Client(replace(MemoryConfig.from_settings(), enabled=False))
    assert not client.available
    with pytest.raises(MemoryProviderUnavailableError):
        await NullMem0Adapter("disabled").get("unknown")


@pytest.mark.asyncio
async def test_provider_timeout_bounds_writes_without_replay(monkeypatch):
    adapter = AsyncMock()
    adapter.available = True
    finish = asyncio.Event()

    async def stalled(_memory_id):
        await finish.wait()

    adapter.delete.side_effect = stalled
    monkeypatch.setattr(Mem0Client, "_build_adapter", AsyncMock(return_value=adapter))
    config = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        mem0_api_key="test-key",
        provider_timeout_seconds=0.02,
        max_concurrency=1,
    )
    client = Mem0Client(config)
    try:
        with pytest.raises(MemoryProviderUnavailableError) as error:
            await asyncio.wait_for(client.delete("memory"), 1)
        assert error.value.kind == "outcome_unknown"
        assert not error.value.retryable
        with pytest.raises(MemoryProviderUnavailableError) as queued:
            await client.delete("other")
        assert queued.value.kind == "timeout"  # Never dispatched behind the uncertain write.
        adapter.delete.assert_awaited_once()
    finally:
        finish.set()


@pytest.mark.asyncio
async def test_initialization_and_concurrency_are_shared_across_user_facades(monkeypatch):
    adapter = AsyncMock()
    entered, finish = asyncio.Event(), asyncio.Event()
    in_flight = peak = 0

    async def get(_memory_id):
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        entered.set()
        await finish.wait()
        in_flight -= 1

    adapter.get.side_effect = get
    build = AsyncMock(return_value=adapter)
    monkeypatch.setattr(Mem0Client, "_build_adapter", build)
    config = replace(MemoryConfig.from_settings(), max_concurrency=1)
    clients = [Mem0Client(config) for _ in range(3)]
    tasks = [asyncio.create_task(client.get(f"user-{n}")) for n, client in enumerate(clients)]
    await asyncio.wait_for(entered.wait(), 1)
    finish.set()
    assert await asyncio.gather(*tasks) == [None, None, None]
    assert peak == 1 and build.await_count == 1
    assert len({client.instance_id for client in clients}) == 1
    rotated = Mem0Client(replace(config, mem0_api_key="different-key"))
    assert rotated.instance_id != clients[0].instance_id
    await close_memory_providers()
    adapter.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_initialization_timeout_keeps_one_factory_and_closes_late_result(monkeypatch):
    adapter = AsyncMock()
    finish = asyncio.Event()

    async def build():
        await finish.wait()
        return adapter

    factory = AsyncMock(side_effect=build)
    monkeypatch.setattr(Mem0Client, "_build_adapter", factory)
    config = replace(MemoryConfig.from_settings(), provider_init_timeout_seconds=0.01)
    clients = [Mem0Client(config), Mem0Client(config)]
    for client in clients:
        with pytest.raises(MemoryProviderUnavailableError, match="timeout"):
            await client.get("m")
    assert factory.await_count == 1
    finish.set()
    await close_memory_providers()
    adapter.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_provider_identity_includes_effective_fallback_credentials(monkeypatch):
    config = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        mem0_mode="oss",
        mem0_oss_llm_provider="openai",
        mem0_oss_llm_model="chosen-model",
        mem0_oss_llm_api_key="",
    )
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "first-key")
    first = Mem0Client(config).instance_id
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "rotated-key")
    second = Mem0Client(config).instance_id
    assert first != second
