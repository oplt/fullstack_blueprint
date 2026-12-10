import asyncio
import json
import logging
from io import StringIO

import httpx
import pytest
from backend.core.errors import register_exception_handlers
from backend.core.middleware.correlation_id import CorrelationIdMiddleware
from backend.core.middleware.request_logging import RequestLoggingMiddleware
from backend.core.observability.logging import (
    CorrelationContextFilter,
    JsonFormatter,
    get_correlation_id,
)
from backend.core.observability.redaction import RedactingFilter
from fastapi import FastAPI


@pytest.mark.asyncio
async def test_concurrent_request_records_and_error_response():
    app = FastAPI()
    register_exception_handlers(app)
    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(CorrelationIdMiddleware)

    @app.get("/records/{item}")
    async def lookup(item: str):
        await asyncio.sleep(0)
        if item == "private-input":
            raise RuntimeError("private-provider-response")
        return {"id": get_correlation_id()}

    output = StringIO()
    handler = logging.StreamHandler(output)
    handler.addFilter(CorrelationContextFilter())
    handler.addFilter(RedactingFilter())
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("backend.request")
    logger.addHandler(handler)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test",
        ) as client:
            success, failure = await asyncio.gather(
                client.get("/records/ok", headers={"X-Request-ID": "one"}),
                client.get("/records/private-input", headers={"X-Request-ID": "two"}),
            )
    finally:
        logger.removeHandler(handler)
    assert success.json() == {"id": "one"}
    assert failure.status_code == 500
    assert failure.headers["x-request-id"] == failure.json()["correlation_id"] == "two"
    records = [json.loads(line) for line in output.getvalue().splitlines()]
    assert len(records) == 2
    assert {(r["status"], r["correlation_id"]) for r in records} == {(200, "one"), (500, "two")}
    assert all(r["route"] == "/records/{item}" and r["duration_ms"] >= 0 for r in records)
    assert "private-" not in output.getvalue()
    assert "RuntimeError" in output.getvalue()
    assert get_correlation_id() is None
