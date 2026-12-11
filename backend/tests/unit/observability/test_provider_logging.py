"""Provider errors caught by services must remain visible without model payloads."""

import asyncio
import logging

import pytest
from backend.modules.ai import reliability
from backend.modules.ai.errors import AiErrorKind, AiProviderError


@pytest.mark.asyncio
async def test_provider_retry_and_terminal_failure_are_distinct(monkeypatch, caplog):
    monkeypatch.setattr(reliability, "_breakers", reliability.CircuitBreaker())
    monkeypatch.setattr(reliability, "_concurrency", reliability.ProviderConcurrency())
    caplog.set_level(logging.DEBUG, logger=reliability.__name__)

    async def fail():
        raise AiProviderError("private-canary", kind=AiErrorKind.TRANSIENT, retryable=True)

    with pytest.raises(AiProviderError):
        await reliability.execute_provider_call(
            provider_key="test",
            model="private-model",
            operation=fail,
            retry_attempts=2,
        )
    retries = [r for r in caplog.records if getattr(r, "event", "") == "provider_retry"]
    terminal = [r for r in caplog.records if getattr(r, "event", "") == "provider_call_complete"]
    assert len(retries) == len(terminal) == 1
    assert retries[0].levelno == logging.WARNING
    assert terminal[0].outcome == "failure" and terminal[0].error_kind == "transient"
    assert terminal[0].duration_ms >= 0
    assert "private" not in caplog.text


@pytest.mark.asyncio
async def test_stream_cancellation_is_visible_without_an_error_stack(monkeypatch, caplog):
    monkeypatch.setattr(reliability, "_breakers", reliability.CircuitBreaker())
    monkeypatch.setattr(reliability, "_concurrency", reliability.ProviderConcurrency())
    caplog.set_level(logging.DEBUG, logger=reliability.__name__)
    with pytest.raises(asyncio.CancelledError):
        async with reliability.provider_stream_guard(provider_key="test", model="private-model"):
            raise asyncio.CancelledError()
    records = [r for r in caplog.records if getattr(r, "event", "") == "provider_call_complete"]
    assert len(records) == 1
    assert records[0].outcome == "cancelled" and records[0].exc_info is None
