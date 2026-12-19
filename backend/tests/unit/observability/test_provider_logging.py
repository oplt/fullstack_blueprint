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
    assert terminal[0].model == "private-model"
    assert terminal[0].stage == "generation"
    assert terminal[0].queue_wait_ms >= 0
    assert "private" not in caplog.text


@pytest.mark.asyncio
async def test_stream_cancellation_is_visible_without_an_error_stack(monkeypatch, caplog):
    monkeypatch.setattr(reliability, "_breakers", reliability.CircuitBreaker(failure_threshold=1))
    monkeypatch.setattr(reliability, "_concurrency", reliability.ProviderConcurrency())
    caplog.set_level(logging.DEBUG, logger=reliability.__name__)
    with pytest.raises(asyncio.CancelledError):
        async with reliability.provider_stream_guard(provider_key="test", model="private-model"):
            raise asyncio.CancelledError()
    assert reliability._breakers.allow("test:private-model")
    records = [r for r in caplog.records if getattr(r, "event", "") == "provider_call_complete"]
    assert len(records) == 1
    assert records[0].outcome == "cancelled" and records[0].exc_info is None


@pytest.mark.asyncio
async def test_provider_queue_wait_is_bounded(monkeypatch, caplog):
    class BusyPool:
        async def acquire(self):
            await asyncio.sleep(1)

    monkeypatch.setattr(reliability, "_concurrency", BusyPool())
    monkeypatch.setattr(reliability.settings, "AI_PROVIDER_QUEUE_TIMEOUT_SECONDS", 0.01)
    caplog.set_level(logging.DEBUG, logger=reliability.__name__)
    with pytest.raises(AiProviderError) as raised:
        async with reliability.provider_stream_guard(provider_key="test", model="test"):
            pytest.fail("Provider queue should time out")
    assert raised.value.kind == AiErrorKind.RATE_LIMIT
    record = next(r for r in caplog.records if getattr(r, "event", "") == "provider_call_complete")
    assert record.queue_wait_ms >= 0


@pytest.mark.asyncio
async def test_stream_records_first_token_once(caplog):
    caplog.set_level(logging.DEBUG, logger=reliability.__name__)
    async with reliability.provider_stream_guard(provider_key="test", model="test") as first_token:
        first_token()
        first_token()
    record = next(r for r in caplog.records if getattr(r, "event", "") == "provider_call_complete")
    assert record.time_to_first_token_ms >= record.queue_wait_ms


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_invalid_request_does_not_disable_provider(monkeypatch, streaming):
    breaker = reliability.CircuitBreaker(failure_threshold=1)
    monkeypatch.setattr(reliability, "_breakers", breaker)

    async def reject():
        raise AiProviderError("invalid input", kind=AiErrorKind.INVALID_REQUEST)

    with pytest.raises(AiProviderError):
        if streaming:
            async with reliability.provider_stream_guard(provider_key="test", model="model"):
                await reject()
        else:
            await reliability.execute_provider_call(
                provider_key="test", model="model", operation=reject
            )
    assert breaker.allow("test:model")
