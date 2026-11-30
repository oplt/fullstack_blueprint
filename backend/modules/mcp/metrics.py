"""Bounded MCP operation labels; no account, tool name, arguments or result labels."""

import asyncio
from contextlib import asynccontextmanager
from time import perf_counter

from prometheus_client import Counter, Gauge, Histogram

requests = Counter("mcp_requests_total", "MCP client operations", ("operation", "outcome"))
duration = Histogram(
    "mcp_request_duration_seconds", "MCP operation duration including queue wait", ("operation",)
)
active_sessions = Gauge("mcp_active_sessions", "Active MCP client sessions")
queue_wait = Histogram("mcp_queue_wait_seconds", "MCP process concurrency wait")
audit_failures = Counter("mcp_audit_failures_total", "MCP audit persistence failures")


@asynccontextmanager
async def operation(name: str, budget_seconds: float, limit: asyncio.Semaphore):
    start = perf_counter()
    outcome = "success"
    try:
        async with asyncio.timeout(budget_seconds):
            waiting = perf_counter()
            async with limit:
                queue_wait.observe(perf_counter() - waiting)
                active_sessions.inc()
                try:
                    yield
                finally:
                    active_sessions.dec()
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    except TimeoutError:
        outcome = "timeout"
        raise
    except Exception:
        outcome = "failed"
        raise
    finally:
        requests.labels(operation=name, outcome=outcome).inc()
        duration.labels(operation=name).observe(perf_counter() - start)
