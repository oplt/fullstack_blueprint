from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.messaging import send_limits, worker
from backend.modules.messaging.models import MessagingJob
from backend.modules.messaging.providers import DeliveryError
from redis.exceptions import ConnectionError

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    "result,code", [(0, "provider_rate_limited"), (-1, "provider_unavailable")]
)
async def test_shared_send_gate_denies_without_provider_call(monkeypatch, result, code):
    redis = SimpleNamespace(eval=AsyncMock(return_value=result))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    with pytest.raises(DeliveryError) as denied:
        await send_limits.admit_send("telegram")
    assert denied.value.code == code
    assert denied.value.retryable is True
    assert denied.value.uncertain is False


async def test_send_gate_fails_closed_when_redis_unavailable(monkeypatch):
    redis = SimpleNamespace(eval=AsyncMock(side_effect=ConnectionError("offline")))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    with pytest.raises(DeliveryError) as denied:
        await send_limits.admit_send("telegram")
    assert denied.value.retryable is True


async def test_worker_does_not_call_provider_when_gate_denies(monkeypatch):
    job = MessagingJob(id="job-1", provider="telegram")
    monkeypatch.setattr(
        worker,
        "_authorize_send",
        AsyncMock(return_value=("telegram", "123", "hello", object(), job)),
    )
    monkeypatch.setattr(
        worker,
        "admit_send",
        AsyncMock(side_effect=DeliveryError("provider_rate_limited", retryable=True)),
    )
    provider = AsyncMock()
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))
    failure = AsyncMock()
    monkeypatch.setattr(worker, "_record_failure", failure)

    await worker.send(object(), "job-1", "claim-1")

    provider.assert_not_awaited()
    assert failure.await_args.args[2].retryable is True
