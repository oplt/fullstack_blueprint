"""Duplicate turn replay distinguishes terminal and in-flight states."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai import stream_routes
from fastapi import HTTPException


def _turn(*, status: str = "completed", run_id: str | None = "run-1"):
    return SimpleNamespace(
        client_request_id="request-1",
        request_hash="hash",
        run_id=run_id,
        conversation_id="conversation-1",
        status=status,
        error_code=None,
    )


def _run(status: str):
    return SimpleNamespace(
        id="run-1",
        status=status,
        provider_key="test",
        model_name="test",
        output_text="persisted answer",
        input_tokens=3,
        output_tokens=2,
    )


def _service(run=None):
    return SimpleNamespace(
        expire_stale_turn=AsyncMock(return_value=False),
        get_run=AsyncMock(return_value=run),
        replay_sources=AsyncMock(return_value=[]),
        pending_approval=AsyncMock(return_value=(None, {})),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "run_status,event", [("completed", "run.completed"), ("failed", "run.failed")]
)
async def test_duplicate_terminal_turn_is_replayed_without_regeneration(run_status, event):
    service = _service(_run(run_status))
    response = await stream_routes._duplicate_turn_response(
        service, _turn(status=run_status), request_hash="hash"
    )
    body = "".join([chunk async for chunk in response.body_iterator])
    assert f"event: {event}" in body
    assert response.headers["x-ai-conversation-id"] == "conversation-1"


@pytest.mark.asyncio
async def test_duplicate_hash_mismatch_is_a_conflict():
    service = _service()
    with pytest.raises(HTTPException) as error:
        await stream_routes._duplicate_turn_response(
            service,
            _turn(),
            request_hash="different",
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_duplicate_in_flight_turn_exposes_state_instead_of_replaying():
    service = _service(_run("running"))
    with pytest.raises(HTTPException) as error:
        await stream_routes._duplicate_turn_response(
            service, _turn(status="streaming"), request_hash="hash"
        )
    assert error.value.status_code == 409
    assert error.value.detail["status"] == "running"


@pytest.mark.asyncio
async def test_duplicate_missing_run_is_not_silently_successful():
    service = _service(None)
    with pytest.raises(HTTPException) as error:
        await stream_routes._duplicate_turn_response(
            service, _turn(run_id="missing"), request_hash="hash"
        )
    assert error.value.status_code == 409
    assert error.value.detail["error_code"] == "run_missing"
