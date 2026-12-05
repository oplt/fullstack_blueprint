"""Bounded MCP operation labels; no account, tool name, arguments or result labels."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from time import perf_counter

from prometheus_client import Counter, Gauge, Histogram

requests = Counter("mcp_requests_total", "MCP client operations", ("operation", "outcome"))
duration = Histogram(
    "mcp_request_duration_seconds", "MCP operation duration including queue wait", ("operation",)
)
active_sessions = Gauge("mcp_active_sessions", "Active MCP client sessions")
queue_wait = Histogram("mcp_queue_wait_seconds", "MCP process concurrency wait")
audit_failures = Counter("mcp_audit_failures_total", "MCP audit persistence failures")
admission_rejections = Counter(
    "mcp_admission_rejections_total", "MCP admission denials", ("reason",)
)
tool_failures = Counter("mcp_tool_failures_total", "MCP call failures", ("reason",))
stage_duration = Histogram("mcp_stage_duration_seconds", "MCP stage duration", ("stage",))
schema_bytes = Histogram(
    "mcp_model_schema_bytes",
    "Bytes of selected MCP tool schemas",
    buckets=(0, 1024, 4096, 16384, 65536, 131072),
)
tool_catalog_size = Histogram(
    "mcp_model_tool_catalog_size",
    "Selected MCP tool count by model catalog",
    buckets=(0, 1, 4, 8, 16, 32, 64),
)
health_failures = Counter(
    "mcp_health_failures_total",
    "MCP health/discovery failures",
    ("reason",),
)


@contextmanager
def measure_stage(stage: str):
    with stage_duration.labels(stage=stage).time():
        yield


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
