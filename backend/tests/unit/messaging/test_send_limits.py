from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from backend.modules.messaging import send_limits, worker
from backend.modules.messaging.providers import DeliveryError
from redis.exceptions import ConnectionError


@pytest.mark.parametrize(
    "state,code",
    [
        (send_limits.CIRCUIT_OPEN_STATE, "provider_unavailable"),
        (send_limits.COOLDOWN_STATE, "provider_rate_limited"),
    ],
)
@pytest.mark.asyncio
async def test_account_circuit_and_cooldown_deny_without_provider_call(monkeypatch, state, code):
    redis = SimpleNamespace(eval=AsyncMock(return_value=[state, 7]))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    with pytest.raises(DeliveryError) as denied:
        await send_limits.admit_send("telegram")
    assert denied.value.code == code
    assert denied.value.retryable is True
    assert denied.value.retry_after_seconds == 7
    assert denied.value.uncertain is False


@pytest.mark.asyncio
async def test_send_gate_fails_closed_when_redis_unavailable(monkeypatch):
    redis = SimpleNamespace(eval=AsyncMock(side_effect=ConnectionError("offline")))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    with pytest.raises(DeliveryError) as denied:
        await send_limits.admit_send("telegram")
    assert denied.value.retryable is True


@pytest.mark.asyncio
async def test_hierarchical_denial_returns_bounded_wait(monkeypatch):
    redis = SimpleNamespace(eval=AsyncMock(side_effect=[[1, 0], [1, 0], [0, 4]]))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)

    with pytest.raises(DeliveryError) as denied:
        await send_limits.admit_send(
            send_limits.SendGateScope("telegram", "account-a", "32470000001")
        )

    assert denied.value.code == "provider_rate_limited"
    assert denied.value.retry_after_seconds == 4
    assert redis.eval.await_count == 3


def test_keys_hash_account_and_recipient_and_isolate_accounts():
    first = send_limits.SendGateScope("telegram", "account-a", "32470000001")
    second = send_limits.SendGateScope("telegram", "account-b", "32470000002")
    first_keys = send_limits._account_keys(first)
    second_keys = send_limits._account_keys(second)

    assert first_keys.open != second_keys.open
    assert "account-a" not in first_keys.open
    assert "32470000001" not in first_keys.open
    assert send_limits._recipient_bucket_key(first) != send_limits._recipient_bucket_key(second)
    assert "32470000001" not in (send_limits._recipient_bucket_key(first) or "")


@pytest.mark.asyncio
async def test_permanent_recipient_failure_does_not_touch_circuit(monkeypatch):
    redis = SimpleNamespace(eval=AsyncMock())
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)

    await send_limits.record_send_result(
        send_limits.SendGateScope("telegram", "account-a", "32470000001"),
        outcome="permanent",
    )

    redis.eval.assert_not_awaited()


@pytest.mark.asyncio
async def test_rate_limit_uses_provider_retry_after_and_opens_no_circuit(monkeypatch):
    redis = SimpleNamespace(eval=AsyncMock(return_value=1))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    scope = send_limits.SendGateScope("telegram", "account-a")

    await send_limits.record_send_result(scope, outcome="rate_limited", retry_after_seconds=12)

    redis.eval.assert_awaited_once_with(
        send_limits._COOLDOWN, 1, send_limits._account_keys(scope).cool, 12
    )


@pytest.mark.asyncio
async def test_transient_failure_is_scoped_to_its_account(monkeypatch):
    redis = SimpleNamespace(eval=AsyncMock(return_value=1))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    first = send_limits.SendGateScope("telegram", "account-a")
    second = send_limits.SendGateScope("telegram", "account-b")

    await send_limits.record_send_result(first, outcome="transient")
    await send_limits.record_send_result(second, outcome="transient")

    first_call = redis.eval.await_args_list[0]
    second_call = redis.eval.await_args_list[1]
    assert first_call == call(
        send_limits._FAILURE,
        4,
        send_limits._account_keys(first).failures,
        send_limits._account_keys(first).open,
        send_limits._account_keys(first).half,
        send_limits._account_keys(first).probe,
        send_limits.CIRCUIT_FAILURE_THRESHOLD,
        send_limits.CIRCUIT_FAILURE_WINDOW_SECONDS,
        send_limits.CIRCUIT_OPEN_SECONDS,
        send_limits.CIRCUIT_HALF_OPEN_SECONDS,
    )
    assert first_call.args[2] != second_call.args[2]


@pytest.mark.parametrize(
    "error,expected",
    [
        (DeliveryError("provider_rate_limited", retryable=True), "rate_limited"),
        (DeliveryError("provider_auth_failed"), "permanent"),
        (DeliveryError("provider_rejected"), "permanent"),
        (DeliveryError("provider_unavailable", uncertain=True), "transient"),
        (DeliveryError("delivery_timeout", uncertain=True), "transient"),
    ],
)
def test_failure_classification(error, expected):
    assert send_limits.classify_delivery_failure(error) == expected


@pytest.mark.asyncio
async def test_worker_does_not_call_provider_when_gate_denies(monkeypatch):
    monkeypatch.setattr(
        worker,
        "_load_gate_scope",
        AsyncMock(return_value=worker.SendScope("telegram", "scope", "32470000001")),
    )
    authorize = AsyncMock()
    monkeypatch.setattr(worker, "_authorize_send", authorize)
    monkeypatch.setattr(
        worker,
        "admit_send",
        AsyncMock(side_effect=DeliveryError("provider_rate_limited", retryable=True)),
    )
    provider = AsyncMock()
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))
    deferral = AsyncMock()
    monkeypatch.setattr(worker, "_defer_before_send", deferral)
    failure = AsyncMock()
    monkeypatch.setattr(worker, "_record_failure", failure)

    await worker.send(object(), "job-1", "claim-1")

    provider.assert_not_awaited()
    authorize.assert_not_awaited()
    failure.assert_not_awaited()
    assert deferral.await_args.args[2].retryable is True


@pytest.mark.asyncio
async def test_success_never_clears_cooldown_and_uses_probe_identity(monkeypatch):
    redis = SimpleNamespace(eval=AsyncMock(return_value=1))
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    scope = send_limits.SendGateScope("telegram", "account-a")
    keys = send_limits._account_keys(scope)

    await send_limits.record_send_result(scope, outcome="success", probe_token="probe-1")  # noqa: S106 - test token

    call_args = redis.eval.await_args
    assert call_args.args[0] == send_limits._SUCCESS
    assert call_args.args[1] == 4
    assert keys.cool not in call_args.args
    assert call_args.args[-1] == "probe-1"


def test_cooldown_is_bounded_and_retains_existing_ttl():
    assert send_limits._cooldown_seconds(60) == 60
    assert send_limits._cooldown_seconds(0) == 1
    assert (
        send_limits._cooldown_seconds(send_limits.MAX_PROVIDER_COOLDOWN_SECONDS + 1)
        == send_limits.MAX_PROVIDER_COOLDOWN_SECONDS
    )
    assert "PTTL" in send_limits._COOLDOWN
    assert "math.max" in send_limits._COOLDOWN


@pytest.mark.asyncio
async def test_half_open_probe_is_released_when_later_bucket_denies(monkeypatch):
    probe_tokens: list[str] = []
    scripts: list[str] = []

    async def evaluate(script, _numkeys, *args):
        scripts.append(script)
        if script == send_limits._CIRCUIT:
            probe_tokens.append(args[-1])
            return [1, 0, args[-1]]
        if script == send_limits._BUCKET:
            return [0, 4]
        return 1

    redis = SimpleNamespace(eval=evaluate)
    monkeypatch.setattr(send_limits, "get_redis_client", lambda: redis)
    scope = send_limits.SendGateScope("telegram", "account-a", "32470000001")

    with pytest.raises(DeliveryError) as denied:
        await send_limits.admit_send(scope)

    assert denied.value.code == "provider_rate_limited"
    assert send_limits._RELEASE_PROBE in scripts
    release_call = scripts.index(send_limits._RELEASE_PROBE)
    assert scripts[release_call] == send_limits._RELEASE_PROBE
    assert probe_tokens


@pytest.mark.asyncio
async def test_worker_forwards_retry_after_and_probe_identity(monkeypatch):
    recorded = AsyncMock()
    monkeypatch.setattr(worker, "record_send_result", recorded)
    scope = worker.SendScope("telegram", "account-a", "32470000001")

    await worker._best_effort_send_result(
        scope,
        "rate_limited",
        retry_after_seconds=60,
        probe_token="probe-1",  # noqa: S106 - test token
    )

    recorded.assert_awaited_once_with(
        worker._gate_scope(scope),
        outcome="rate_limited",
        retry_after_seconds=60,
        probe_token="probe-1",  # noqa: S106 - test token
    )


@pytest.mark.asyncio
async def test_worker_forwards_provider_retry_after_from_delivery_failure(monkeypatch):
    context = worker.DeliveryContext(
        job_id="job-1",
        token="claim-1",  # noqa: S106 - test send token
        provider="telegram",
        address="123",
        body="hello",
        credentials=object(),
    )
    monkeypatch.setattr(
        worker,
        "_load_gate_scope",
        AsyncMock(return_value=worker.SendScope("telegram", "account-a", "32470000001")),
    )
    monkeypatch.setattr(worker, "admit_send", AsyncMock(return_value=None))
    monkeypatch.setattr(worker, "_authorize_send", AsyncMock(return_value=context))
    monkeypatch.setattr(worker, "_record_failure", AsyncMock())
    recorded = AsyncMock()
    monkeypatch.setattr(worker, "record_send_result", recorded)

    async def rate_limited(_client, _address, _text, _credentials):
        raise DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=60)

    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=rate_limited))

    await worker.send(object(), "job-1", "claim-1")

    recorded.assert_awaited_once()
    kwargs = recorded.await_args.kwargs
    assert kwargs["outcome"] == "rate_limited"
    assert kwargs["retry_after_seconds"] == 60
    assert kwargs["probe_token"] is None
