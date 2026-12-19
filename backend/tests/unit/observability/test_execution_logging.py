"""Operational boundaries preserve context and never include business payloads."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from backend.api import lifecycle
from backend.core.middleware import request_logging
from backend.core.middleware.correlation_id import CorrelationIdMiddleware
from backend.core.middleware.request_logging import RequestLoggingMiddleware
from backend.core.observability.logging import (
    CorrelationContextFilter,
    get_correlation_id,
    reset_correlation_id,
    set_correlation_id,
)
from backend.modules.messaging import supervisor
from backend.workers import async_dispatch as dispatch
from fastapi import FastAPI


@pytest.mark.asyncio
async def test_startup_failure_is_logged_at_its_owner_with_safe_frames(
    monkeypatch, correlated_logs
):
    for flag in (
        "RAG_ENABLED",
        "MEMORY_ENABLED",
        "MESSAGING_ENABLED",
        "STT_ENABLED",
        "AI_MCP_ENABLED",
    ):
        monkeypatch.setattr(lifecycle.settings, flag, False)
    monkeypatch.setattr(lifecycle.settings, "STORAGE_BUCKET", "")

    async def unavailable():
        raise RuntimeError("private-canary")

    monkeypatch.setattr(lifecycle, "ping_redis", unavailable)
    with pytest.raises(RuntimeError, match="private-canary"):
        async with lifecycle.lifespan(FastAPI()):
            pytest.fail("Startup must fail")
    records = [
        r
        for r in correlated_logs.records
        if getattr(r, "event", "") == "application_lifecycle_failed"
    ]
    assert len(records) == 1
    assert records[0].operation == "startup" and records[0].exc_info


@pytest.fixture
def correlated_logs(caplog):
    context_filter = CorrelationContextFilter()
    caplog.handler.addFilter(context_filter)
    caplog.set_level(logging.DEBUG)
    try:
        yield caplog
    finally:
        caplog.handler.removeFilter(context_filter)


@pytest.mark.asyncio
async def test_messaging_tasks_and_done_callbacks_share_isolated_job_context(
    monkeypatch, correlated_logs
):
    monkeypatch.setattr(supervisor.settings, "MESSAGING_WORKER_CONCURRENCY", 2)
    jobs = iter([("job-one", "lease-one"), ("job-two", "lease-two")])

    async def claim():
        return next(jobs, None)

    seen = []

    async def process(_client, job_id, _lease):
        await asyncio.sleep(0)
        seen.append((job_id, get_correlation_id()))
        raise RuntimeError("private-canary")

    running = set()
    await supervisor.fill(running, None, claim, process, asyncio.Event(), asyncio.Event())
    await asyncio.gather(*running, return_exceptions=True)
    assert sorted(seen) == [("job-one", "job-one"), ("job-two", "job-two")]
    records = [
        r for r in correlated_logs.records if getattr(r, "event", "") == "messaging_job_failed"
    ]
    assert {r.correlation_id for r in records} == {"job-one", "job-two"}
    assert {r.task_id for r in records} == {"job-one", "job-two"}
    assert get_correlation_id() is None


@pytest.mark.asyncio
async def test_broker_publication_preserves_context_in_isolated_threads(
    monkeypatch, correlated_logs
):
    monkeypatch.setattr(dispatch.settings, "CELERY_TASK_ALWAYS_EAGER", False)

    def publish(**kwargs):
        assert get_correlation_id() == kwargs["headers"]["x-request-id"]
        return SimpleNamespace(id=kwargs["task_id"])

    async def enqueue(identifier):
        token = set_correlation_id(identifier)
        try:
            return await dispatch.dispatch_background_job(
                target=lambda: None,
                kwargs={},
                celery_task=Mock(apply_async=publish),
                celery_kwargs={},
                queue="default",
                job_name="test",
                task_id=identifier,
            )
        finally:
            reset_correlation_id(token)

    try:
        assert await asyncio.gather(enqueue("request-one"), enqueue("request-two")) == [
            "request-one",
            "request-two",
        ]
    finally:
        await asyncio.to_thread(dispatch.shutdown_background_runtime)
    assert get_correlation_id() is None
    publications = [r for r in correlated_logs.records if r.name == dispatch.__name__]
    assert {r.correlation_id for r in publications} == {"request-one", "request-two"}


@pytest.mark.asyncio
async def test_eager_jobs_log_one_outcome_with_duration_and_context(monkeypatch, correlated_logs):
    monkeypatch.setattr(dispatch.settings, "CELERY_TASK_ALWAYS_EAGER", True)

    def execute(*, fail):
        if fail:
            raise RuntimeError("private-canary")

    token = set_correlation_id("request-eager")
    try:
        for fail in (False, True):
            dispatch.dispatch_background_sync_job(
                target=execute,
                kwargs={"fail": fail},
                celery_task=None,
                celery_kwargs={},
                queue="default",
                job_name="test",
                task_id=f"job-{fail}",
            )
        await asyncio.to_thread(dispatch.shutdown_background_runtime)
    finally:
        reset_correlation_id(token)
    outcomes = [
        r
        for r in correlated_logs.records
        if getattr(r, "event", "")
        in {
            "eager_job_complete",
            "eager_job_failed",
        }
    ]
    assert len(outcomes) == 2
    assert {r.outcome for r in outcomes} == {"success", "failure"}
    assert all(r.correlation_id == "request-eager" and r.duration_ms >= 0 for r in outcomes)
    assert get_correlation_id() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled"])
async def test_request_outcomes_preserve_correlation_and_reset_context(outcome, correlated_logs):
    async def endpoint(scope, _receive, send):
        scope["route"] = SimpleNamespace(path="/items/{item_id}")
        await asyncio.sleep(0)
        if outcome == "failed":
            raise RuntimeError("private-canary")
        if outcome == "cancelled":
            raise asyncio.CancelledError()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def request(identifier):
        messages = []

        async def send(message):
            messages.append(message)

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/items/private-canary",
            "headers": [(b"x-request-id", identifier.encode())],
        }
        app = CorrelationIdMiddleware(RequestLoggingMiddleware(endpoint))
        if outcome == "success":
            await app(scope, None, send)
            assert (b"x-request-id", identifier.encode()) in messages[0]["headers"]
        else:
            error = RuntimeError if outcome == "failed" else asyncio.CancelledError
            with pytest.raises(error):
                await app(scope, None, send)
        assert get_correlation_id() is None

    await asyncio.gather(request("request-one"), request("request-two"))
    records = [r for r in correlated_logs.records if getattr(r, "event", "") == "request_complete"]
    assert len(records) == 2
    assert {r.correlation_id for r in records} == {"request-one", "request-two"}
    assert all(r.outcome == outcome and r.duration_ms >= 0 for r in records)
    assert all(r.route == "/items/{item_id}" for r in records)


def test_unmatched_route_logs_only_safe_dev_path(monkeypatch, correlated_logs):
    monkeypatch.setattr(request_logging.settings, "APP_ENV", "dev")
    request_logging.RequestLoggingMiddleware._record(
        {"type": "http", "method": "GET", "path": "/health/missing"},
        0.0,
        404,
        None,
    )
    request_logging.RequestLoggingMiddleware._record(
        {"type": "http", "method": "GET", "path": "/secret@email"},
        0.0,
        404,
        None,
    )
    records = [r for r in correlated_logs.records if getattr(r, "event", "") == "unmatched_route"]
    assert [r.request_path for r in records] == ["/health/missing", "<redacted>"]
