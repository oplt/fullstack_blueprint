"""Distributed admission against a disposable Redis server."""

import asyncio
import os
from contextvars import ContextVar
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from backend.core import rate_limit
from backend.core.config import settings
from backend.modules.mcp.admission import admission
from backend.modules.mcp.errors import McpErrorKind, McpFailure
from redis.asyncio import Redis

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def test_workers_share_admission_and_release_on_cancellation(monkeypatch):
    url = os.environ["REDIS_URL"]
    if urlsplit(url).port == 1:
        pytest.skip("Requires disposable Redis")
    first = Redis.from_url(url)
    second = Redis.from_url(url)
    redis = ContextVar("worker_redis", default=first)
    monkeypatch.setattr(rate_limit, "get_redis_client", redis.get)
    monkeypatch.setattr(settings, "AI_MCP_MAX_CONCURRENT_CALLS", 2)
    entered = asyncio.Event()
    endpoint = "https://one.example/mcp"

    async def hold():
        async with admission("owner", endpoint, 5):
            entered.set()
            await asyncio.Event().wait()

    operation = asyncio.create_task(hold())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        token = redis.set(second)
        try:
            with pytest.raises(McpFailure) as error:
                async with admission("owner", "https://two.example/mcp", 5):
                    pytest.fail("A second worker bypassed the principal limit")
            assert error.value.reason == McpErrorKind.RATE_LIMITED
            async with admission("other", "https://two.example/mcp", 5):
                pass
            operation.cancel()
            with pytest.raises(asyncio.CancelledError):
                await operation
            async with admission("owner", endpoint, 5):
                pass
        finally:
            redis.reset(token)
    finally:
        if not operation.done():
            operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
        await first.aclose()
        await second.aclose()


async def test_mcp_limiter_fails_closed_even_when_generic_limiter_fails_open(monkeypatch):
    class RedisDown:
        async def eval(self, *_args):
            raise OSError("Redis unavailable")

    monkeypatch.setattr(settings, "RATE_LIMIT_FAIL_OPEN", True)
    monkeypatch.setattr(rate_limit, "get_redis_client", RedisDown)
    with pytest.raises(McpFailure) as error:
        async with admission("owner", "https://one.example/mcp", 5):
            pytest.fail("Unavailable limiter permitted a remote session")
    assert error.value.reason == McpErrorKind.UNAVAILABLE


async def test_expired_lease_is_reclaimed_without_releasing_a_different_worker(monkeypatch):
    url = os.environ["REDIS_URL"]
    if urlsplit(url).port == 1:
        pytest.skip("Requires disposable Redis")
    client = Redis.from_url(url)
    monkeypatch.setattr(rate_limit, "get_redis_client", lambda: client)
    key = f"test:mcp:{uuid4()}"
    try:
        abandoned = await rate_limit.acquire_concurrency_lease(key, 1, 1, fail_closed=True)
        assert abandoned
        assert await rate_limit.acquire_concurrency_lease(key, 1, 1, fail_closed=True) is None
        await asyncio.sleep(1.05)
        replacement = await rate_limit.acquire_concurrency_lease(key, 1, 10, fail_closed=True)
        assert replacement and replacement != abandoned
        await rate_limit.release_concurrency_lease(key, abandoned)
        assert await rate_limit.acquire_concurrency_lease(key, 1, 1, fail_closed=True) is None
        await rate_limit.release_concurrency_lease(key, replacement)
    finally:
        await client.aclose()
