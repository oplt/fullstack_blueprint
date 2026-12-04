"""Distributed MCP admission using short Redis leases and immediate backpressure."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from math import ceil
from urllib.parse import urlsplit

from fastapi import HTTPException

from backend.core.config import settings
from backend.core.rate_limit import ConcurrencyLimitExceeded, distributed_concurrency_slot
from backend.modules.mcp.errors import McpErrorKind, McpFailure
from backend.modules.mcp.metrics import admission_rejections, measure_stage
from backend.modules.mcp.registry import digest


@asynccontextmanager
async def admission(principal: str | None, destination: str, seconds: float) -> AsyncIterator[None]:
    if principal is None:
        # In-process protocol adapters have no persisted account.
        yield
        return
    limit = settings.AI_MCP_MAX_CONCURRENT_CALLS
    ttl = ceil(seconds) + 5
    # Acquire the narrower quotas first. An overloaded principal can only occupy
    # their own quota, and busy requests receive backpressure instead of queuing.
    scopes = (
        (f"principal:{digest(principal)}", max(1, limit // 2)),
        (f"server:{digest(urlsplit(destination).hostname)}", max(1, limit - 1)),
        ("global", limit),
    )
    async with AsyncExitStack() as leases, asyncio.timeout(seconds):
        with measure_stage("admission"):
            try:
                for key, maximum in scopes:
                    await leases.enter_async_context(
                        distributed_concurrency_slot(
                            key=f"mcp:admission:{key}",
                            limit=maximum,
                            ttl_seconds=ttl,
                            fail_closed=True,
                        )
                    )
            except ConcurrencyLimitExceeded:
                admission_rejections.labels(reason="rate_limited").inc()
                raise McpFailure(McpErrorKind.RATE_LIMITED) from None
            except HTTPException:
                admission_rejections.labels(reason="unavailable").inc()
                raise McpFailure(McpErrorKind.UNAVAILABLE) from None
        yield
