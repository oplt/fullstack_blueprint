import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.messaging import worker
from backend.modules.messaging.models import MessagingJob
from backend.modules.messaging.providers import DeliveryError
from fastapi import HTTPException

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    ("kind", "status", "expected"),
    [
        (AiErrorKind.AUTHENTICATION, 502, ("ai_authentication_failed", False)),
        (AiErrorKind.CONFIGURATION, 422, ("ai_configuration_invalid", False)),
        (AiErrorKind.INVALID_REQUEST, 422, ("ai_request_invalid", False)),
        (AiErrorKind.BUDGET_EXCEEDED, 429, ("ai_budget_exceeded", False)),
        (AiErrorKind.RATE_LIMIT, 429, ("ai_execution_failed", True)),
        (AiErrorKind.TIMEOUT, 504, ("ai_timeout", True)),
    ],
)
async def test_ai_failure_classification_uses_provider_cause(kind, status, expected):
    try:
        raise HTTPException(status_code=status, detail="redacted") from AiProviderError(
            "provider failure", kind=kind
        )
    except HTTPException as exc:
        assert worker._classify_ai_failure(exc) == expected


async def test_completed_ai_run_is_reused_after_job_commit_gap(monkeypatch):
    run = SimpleNamespace(
        id="run-1",
        user_id="owner-1",
        status="completed",
        output_text="previous answer",
        origin="messaging",
        prompt_version_id="version-1",
    )
    repository = SimpleNamespace(get_run_for_user=AsyncMock(return_value=run))
    monkeypatch.setattr(worker, "AiRunService", lambda _db: SimpleNamespace(repo=repository))
    result = SimpleNamespace(scalar_one_or_none=lambda: "job-1")
    db = SimpleNamespace(execute=AsyncMock(return_value=result), commit=AsyncMock())
    job = MessagingJob(id="job-1", ai_run_id="run-1", prompt_version_id="version-1")

    recovered = await worker._resume_generation(db, job, "owner-1", "claim-1")

    assert recovered is True
    repository.get_run_for_user.assert_awaited_once_with("owner-1", "run-1")
    db.execute.assert_awaited_once()
    db.commit.assert_awaited_once()


async def test_running_ai_run_is_not_inferred_or_retried(monkeypatch):
    run = SimpleNamespace(
        id="run-1",
        user_id="owner-1",
        status="running",
        output_text=None,
        origin="messaging",
        prompt_version_id="version-1",
    )
    repository = SimpleNamespace(get_run_for_user=AsyncMock(return_value=run))
    monkeypatch.setattr(worker, "AiRunService", lambda _db: SimpleNamespace(repo=repository))
    failed = AsyncMock()
    monkeypatch.setattr(worker, "_fail_generation", failed)
    db = SimpleNamespace(rollback=AsyncMock())
    job = MessagingJob(id="job-1", ai_run_id="run-1", prompt_version_id="version-1")

    recovered = await worker._resume_generation(db, job, "owner-1", "claim-1")

    assert recovered is False
    db.rollback.assert_awaited_once()
    failed.assert_awaited_once_with("job-1", "claim-1", "ai_generation_uncertain", retryable=False)


async def test_unexpected_generation_error_is_permanent(monkeypatch):
    class BrokenSession:
        async def __aenter__(self):
            raise RuntimeError("unexpected setup error")

        async def __aexit__(self, _type, _value, _traceback):
            return False

    failed = AsyncMock()
    monkeypatch.setattr(worker, "SessionLocal", BrokenSession)
    monkeypatch.setattr(worker, "_fail_generation", failed)

    assert await worker.generate("job-1", "claim-1") is False
    failed.assert_awaited_once_with("job-1", "claim-1", "ai_execution_failed", retryable=False)


async def test_send_timeout_marks_delivery_uncertain_without_retry(monkeypatch):
    context = worker.DeliveryContext(
        job_id="job-1",
        token="claim-1",  # noqa: S106 - test send token
        provider="telegram",
        address="123",
        body="hello",
        credentials=object(),
    )
    monkeypatch.setattr(
        worker, "_load_gate_scope", AsyncMock(return_value=worker.SendScope("telegram", "scope"))
    )
    monkeypatch.setattr(worker, "_authorize_send", AsyncMock(return_value=context))
    record_failure = AsyncMock()
    circuit = AsyncMock(side_effect=RuntimeError("redis unavailable"))

    async def stalled_send(_client, _address, _text, _credentials):
        await asyncio.sleep(1)

    monkeypatch.setattr(worker, "_record_failure", record_failure)
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "record_send_result", circuit)
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=stalled_send))
    monkeypatch.setattr(worker.settings, "MESSAGING_SEND_TIMEOUT_SECONDS", 0.001)

    await worker.send(object(), "job-1", "claim-1")

    failure = record_failure.await_args.args[2]
    assert isinstance(failure, DeliveryError)
    assert failure.code == "delivery_timeout"
    assert failure.uncertain is True


async def test_correlated_run_with_wrong_tenant_is_rejected():
    job = MessagingJob(
        id="job-1",
        ai_run_id="run-1",
        ai_run_phase="completed",
        prompt_version_id="version-1",
        tenant_id="org-1",
    )
    run = SimpleNamespace(
        id="run-1",
        user_id="owner-1",
        origin="messaging",
        prompt_version_id="version-1",
        tenant_id="other-org",
        status="completed",
        output_text="answer",
    )

    state, reply = worker._correlated_run_state(job, run, "owner-1")

    assert state == "mismatch"
    assert reply is None
