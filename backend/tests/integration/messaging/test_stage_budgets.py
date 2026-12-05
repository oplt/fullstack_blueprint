"""P1-02: split generation/delivery budgets, deadlines and AI run recovery."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.ai.models import AiPromptTemplate, AiPromptVersion, AiRun
from backend.modules.messaging import worker
from backend.modules.messaging.models import MessagingJob, now
from backend.modules.messaging.providers import DeliveryError, DeliveryResult
from backend.tests.factories.messaging import seed_account

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]

_VERSION_UNSET = object()


def scheduled_job(link, *, status="ready_to_send", suffix="job", **values):
    defaults = dict(
        id=suffix,
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider=link.provider,
        event_key=suffix,
        direction="outbound",
        text="hello",
        status=status,
        reply="cached answer" if status == "ready_to_send" else None,
        deadline_at=now() + timedelta(hours=1),
        next_attempt_at=now(),
    )
    defaults.update(values)
    return MessagingJob(**defaults)


async def seed_completed_run(  # noqa: PLR0913 - explicit fixture parameters
    db,
    link,
    *,
    run_id="run-1",
    version_id="version-1",
    run_version_id=_VERSION_UNSET,
    output="answer",
    status="completed",
    origin="messaging",
):
    template = AiPromptTemplate(
        id=f"template-{run_id}",
        user_id=link.user_id,
        key=f"messaging-{run_id}",
        name="Messaging",
    )
    version = AiPromptVersion(
        id=version_id,
        prompt_template_id=template.id,
        version_number=1,
        provider_key="openai_compatible",
        model_name="local",
        user_prompt_template="{user_message}",
        is_published=True,
    )
    db.add_all([template, version])
    await db.flush()
    run = AiRun(
        id=run_id,
        user_id=link.user_id,
        prompt_version_id=version_id if run_version_id is _VERSION_UNSET else run_version_id,
        origin=origin,
        provider_key="openai_compatible",
        model_name="local",
        status=status,
        output_text=output,
    )
    db.add(run)
    await db.commit()
    return run


async def test_expired_pending_job_is_not_claimed_before_maintenance(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    db.add(scheduled_job(link, status="pending", deadline_at=now() - timedelta(seconds=1)))
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    assert await worker.claim() is None


async def test_generation_budget_does_not_block_delivery_claim(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        generation_attempt_count=settings.MESSAGING_MAX_ATTEMPTS,
        delivery_attempt_count=0,
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    claimed = await worker.claim()

    assert claimed is not None and claimed[0] == job.id
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.generation_attempt_count == settings.MESSAGING_MAX_ATTEMPTS
    # Delivery is reserved at the send fence, not by the ready-to-send claim.
    assert fresh.delivery_attempt_count == 0
    assert fresh.attempt_count == 0


async def test_completed_generation_at_final_attempt_recovers_for_delivery(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_completed_run(db, link)
    job = scheduled_job(
        link,
        status="generating",
        generation_attempt_count=settings.MESSAGING_MAX_ATTEMPTS,
        delivery_attempt_count=0,
        reply=None,
        ai_run_id="run-1",
        ai_run_phase="completed",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() - timedelta(seconds=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())
    provider = AsyncMock(return_value=DeliveryResult("recovered-message", now()))
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))

    async with sessions() as recovery:
        await worker._recover_expired(recovery)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.reply == "answer"
    assert fresh.generation_attempt_count == settings.MESSAGING_MAX_ATTEMPTS
    assert fresh.delivery_attempt_count == 0
    claimed = await worker.claim()
    assert claimed is not None
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_attempt_count == 0

    await worker.process(object(), *claimed)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert provider.await_count == 1
    assert provider.await_args.args[2] == "answer"
    assert fresh.status == "accepted"
    assert fresh.provider_message_id == "recovered-message"
    assert fresh.delivery_attempt_count == 1
    assert fresh.generation_attempt_count == settings.MESSAGING_MAX_ATTEMPTS


@pytest.mark.parametrize(
    ("run_id", "run_kwargs", "job_values", "expected_error"),
    [
        (
            "run-origin",
            {"version_id": "version-origin", "origin": "application"},
            {"prompt_version_id": "version-origin"},
            "ai_run_mismatch",
        ),
        (
            "run-version",
            {"version_id": "version-version", "run_version_id": "version-version"},
            {"prompt_version_id": "other-version"},
            "ai_run_mismatch",
        ),
        (
            "run-null-version",
            {"version_id": "version-null", "run_version_id": None},
            {"prompt_version_id": "version-null"},
            "ai_run_mismatch",
        ),
        (
            "run-owner",
            {"version_id": "version-owner"},
            {"prompt_version_id": "version-owner", "owner_user_id": "other-owner"},
            "ai_generation_uncertain",
        ),
        (
            "run-running",
            {"version_id": "version-running", "status": "running", "output": None},
            {"prompt_version_id": "version-running"},
            "ai_generation_uncertain",
        ),
        (
            "run-empty",
            {"version_id": "version-empty", "output": ""},
            {"prompt_version_id": "version-empty"},
            "empty_ai_response",
        ),
    ],
)
async def test_recovery_rejects_invalid_correlated_runs(
    messaging_db, monkeypatch, run_id, run_kwargs, job_values, expected_error
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_completed_run(db, link, run_id=run_id, **run_kwargs)
    job = scheduled_job(
        link,
        status="generating",
        generation_attempt_count=settings.MESSAGING_MAX_ATTEMPTS,
        reply=None,
        ai_run_id=run_id,
        ai_run_phase="completed",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() - timedelta(seconds=1),
        **job_values,
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    async with sessions() as recovery:
        await worker._recover_expired(recovery)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == expected_error
    assert fresh.reply is None
    assert fresh.claim_token is None and fresh.lease_expires_at is None
    assert fresh.generation_attempt_count == settings.MESSAGING_MAX_ATTEMPTS


async def test_recovery_does_not_promote_a_completed_run_after_deadline(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_completed_run(db, link)
    job = scheduled_job(
        link,
        status="generating",
        generation_attempt_count=settings.MESSAGING_MAX_ATTEMPTS,
        reply=None,
        ai_run_id="run-1",
        ai_run_phase="completed",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() - timedelta(seconds=1),
        deadline_at=now() - timedelta(seconds=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    async with sessions() as recovery:
        await worker._recover_expired(recovery)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == "queue_age_exceeded"
    assert fresh.reply is None


async def test_competing_recoverers_promote_completed_run_once(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_completed_run(db, link)
    job = scheduled_job(
        link,
        status="generating",
        generation_attempt_count=settings.MESSAGING_MAX_ATTEMPTS,
        reply=None,
        ai_run_id="run-1",
        ai_run_phase="completed",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() - timedelta(seconds=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    async def recover():
        async with sessions() as recovery:
            await worker._recover_expired(recovery)

    await asyncio.gather(recover(), recover())

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.reply == "answer"
    assert fresh.generation_attempt_count == settings.MESSAGING_MAX_ATTEMPTS
    assert fresh.claim_token is None and fresh.lease_expires_at is None


async def test_generation_retry_does_not_exceed_deadline(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="generating",
        deadline_at=now() + timedelta(seconds=1),
        generation_attempt_count=1,
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
        reply=None,
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._fail_generation(job.id, "token", "ai_timeout", retryable=True)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == "retry_after_exceeds_queue_age"
    assert fresh.next_attempt_at <= fresh.deadline_at


async def test_delivery_retry_preserves_completed_generation(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="sending",
        delivery_attempt_count=1,
        reply="cached answer",
        ai_run_id="run-1",
        ai_run_phase="completed",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        send_token="token",  # noqa: S106 - test send token
        lease_expires_at=now() + timedelta(minutes=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._record_failure(
        job.id,
        "token",
        DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=1),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.reply == "cached answer"
    assert fresh.ai_run_id == "run-1"
    assert fresh.prompt_version_id == "version-1"
    assert fresh.delivery_attempt_count == 1
    assert fresh.send_token is None
    assert fresh.claim_token is None


async def test_delivery_retry_beyond_deadline_fails_without_requeue(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="sending",
        delivery_attempt_count=1,
        claim_token="token",  # noqa: S106 - test fencing token
        send_token="token",  # noqa: S106 - test send token
        lease_expires_at=now() + timedelta(minutes=1),
        deadline_at=now() + timedelta(seconds=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._record_failure(
        job.id,
        "token",
        DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=60),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error in {"retry_after_exceeds_queue_age", "queue_age_exceeded"}


async def test_definitive_429_clears_send_token_and_next_attempt_succeeds(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(link, status="ready_to_send")
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())

    calls: list[int] = []

    async def deliver(_client, _address, _text, _credentials):
        calls.append(1)
        if len(calls) == 1:
            raise DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=1)
        return DeliveryResult("remote-message", now())

    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=deliver))

    first = await worker.claim()
    assert first is not None
    await worker.process(object(), *first)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert len(calls) == 1
    assert fresh.status == "ready_to_send"
    assert fresh.send_token is None
    assert fresh.claim_token is None
    assert fresh.delivery_attempt_count == 1

    # Advance the durable due time instead of sleeping through the backoff.
    fresh.next_attempt_at = now() - timedelta(seconds=1)
    await db.commit()

    second = await worker.claim()
    assert second is not None
    assert second[1] != first[1]
    await worker.process(object(), *second)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert len(calls) == 2
    assert fresh.status == "accepted"
    assert fresh.provider_message_id == "remote-message"
    assert fresh.send_token == second[1]
    assert fresh.claim_token is None
    assert fresh.generation_attempt_count == 0
    assert fresh.delivery_attempt_count == 2


async def test_429_retry_reuses_completed_generation_without_model_call(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="ready_to_send",
        direction="inbound",
        generation_attempt_count=1,
        ai_run_id="run-1",
        ai_run_phase="completed",
        prompt_version_id="version-1",
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())

    calls: list[int] = []

    async def deliver(_client, _address, _text, _credentials):
        calls.append(1)
        if len(calls) == 1:
            raise DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=1)
        return DeliveryResult("remote-inbound", now())

    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=deliver))

    first = await worker.claim()
    assert first is not None
    await worker.process(object(), *first)
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.generation_attempt_count == 1
    assert fresh.send_token is None

    fresh.next_attempt_at = now() - timedelta(seconds=1)
    await db.commit()
    second = await worker.claim()
    assert second is not None
    await worker.process(object(), *second)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert len(calls) == 2
    assert fresh.status == "accepted"
    assert fresh.provider_message_id == "remote-inbound"
    assert fresh.generation_attempt_count == 1
    assert fresh.ai_run_id == "run-1"


async def test_stale_send_token_cannot_mutate_retry_attempt(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(link, status="sending", delivery_attempt_count=1)
    job.claim_token = "first-token"  # noqa: S105 - test fencing token
    job.send_token = "first-token"  # noqa: S105 - test send token
    job.lease_expires_at = now() + timedelta(minutes=1)
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._record_failure(
        job.id,
        "first-token",
        DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=1),
    )
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.send_token is None

    # A completion for the released token must not touch the retryable row.
    await worker._record_success(job.id, "first-token", "stale-message")
    await worker._record_failure(job.id, "first-token", DeliveryError("provider_rejected"))
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.provider_message_id is None
    assert fresh.send_token is None

    fresh.next_attempt_at = now() - timedelta(seconds=1)
    await db.commit()
    second = await worker.claim()
    assert second is not None and second[1] != "first-token"
    assert await worker._authorize_send(job.id, second[1]) is not None

    # Stale first-token completions still cannot alter the second attempt.
    await worker._record_success(job.id, "first-token", "stale-message")
    await worker._record_failure(job.id, "first-token", DeliveryError("provider_rejected"))
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "sending"
    assert fresh.send_token == second[1]

    await worker._record_success(job.id, second[1], "fresh-message")
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "accepted"
    assert fresh.provider_message_id == "fresh-message"


async def test_uncertain_delivery_is_never_automatically_resent(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(link, status="sending", delivery_attempt_count=1)
    job.claim_token = "attempt"  # noqa: S105 - test fencing token
    job.send_token = "attempt"  # noqa: S105 - test send token
    job.lease_expires_at = now() + timedelta(minutes=1)
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._record_failure(
        job.id, "attempt", DeliveryError("provider_unavailable", uncertain=True)
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "uncertain"
    assert fresh.delivery_status == "uncertain"
    assert fresh.send_token == "attempt"  # noqa: S105 - test send token
    # Even if the due time were moved forward, uncertain work is not claimable.
    fresh.next_attempt_at = now() - timedelta(seconds=1)
    await db.commit()
    assert await worker.claim() is None


async def test_recovery_repairs_definitive_and_quarantines_ambiguous_stale_tokens(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    definitive = scheduled_job(
        link,
        suffix="definitive",
        status="ready_to_send",
        send_token="old-definitive",  # noqa: S106 - test send token
        error="provider_rate_limited",
    )
    ambiguous = scheduled_job(
        link,
        suffix="ambiguous",
        status="ready_to_send",
        send_token="old-ambiguous",  # noqa: S106 - test send token
        error="delivery_unconfirmed",
    )
    db.add_all([definitive, ambiguous])
    await db.commit()

    async with sessions() as recovery:
        await worker._recover_expired(recovery)

    repaired = await db.get(MessagingJob, definitive.id, populate_existing=True)
    assert repaired.status == "ready_to_send"
    assert repaired.send_token is None
    quarantined = await db.get(MessagingJob, ambiguous.id, populate_existing=True)
    assert quarantined.status == "uncertain"
    assert quarantined.delivery_status == "uncertain"
    assert quarantined.send_token == "old-ambiguous"  # noqa: S105 - test send token

    monkeypatch.setattr(worker, "SessionLocal", sessions)
    claimed = await worker.claim()
    assert claimed is not None and claimed[0] == definitive.id


async def test_admission_deferral_does_not_consume_delivery_attempt(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="ready_to_send",
        delivery_attempt_count=2,
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._defer_before_send(
        job.id,
        "token",
        DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=1),
    )

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    # Deferrals never refund or charge provider attempts.
    assert fresh.delivery_attempt_count == 2
    assert fresh.attempt_count == 0
    assert fresh.admission_deferrals == 1


async def test_first_inbound_help_send_reserves_delivery_at_fence(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(link, status="pending", direction="inbound", text="/help")
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())
    provider = AsyncMock(return_value=DeliveryResult("help-message", now()))
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))

    claim = await worker.claim()
    assert claim is not None
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.generation_attempt_count == 1
    assert fresh.delivery_attempt_count == 0
    assert fresh.attempt_count == 1

    await worker.process(object(), *claim)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert provider.await_count == 1
    assert fresh.status == "accepted"
    assert fresh.provider_message_id == "help-message"
    assert fresh.generation_attempt_count == 1
    assert fresh.delivery_attempt_count == 1
    assert fresh.attempt_count == 2


async def test_repeated_gate_denials_preserve_generation_and_delivery_budgets(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(link, status="pending", direction="inbound", text="/status")
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())
    monkeypatch.setattr(
        worker,
        "admit_send",
        AsyncMock(
            side_effect=DeliveryError(
                "provider_rate_limited", retryable=True, retry_after_seconds=1
            )
        ),
    )
    provider = AsyncMock(return_value=DeliveryResult("status-message", now()))
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))

    # First denial follows an immediately generated reply; the second follows a
    # ready-to-send claim. Neither may touch a provider budget.
    for expected in (1, 2):
        claim = await worker.claim()
        assert claim is not None
        await worker.process(object(), *claim)
        fresh = await db.get(MessagingJob, job.id, populate_existing=True)
        assert fresh.status == "ready_to_send"
        assert fresh.generation_attempt_count == 1
        assert fresh.delivery_attempt_count == 0
        assert fresh.attempt_count == 1
        assert fresh.admission_deferrals == expected
        fresh.next_attempt_at = now() - timedelta(seconds=1)
        await db.commit()

    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    claim = await worker.claim()
    assert claim is not None
    await worker.process(object(), *claim)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert provider.await_count == 1
    assert fresh.status == "accepted"
    assert fresh.generation_attempt_count == 1
    assert fresh.delivery_attempt_count == 1
    assert fresh.attempt_count == 2
    assert fresh.admission_deferrals == 2


async def test_crash_before_send_fence_does_not_consume_delivery_attempt(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(link, status="ready_to_send")
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    claim = await worker.claim()
    assert claim is not None
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_attempt_count == 0
    assert fresh.attempt_count == 0

    # Crash after the ready claim but before the send fence: the lease expires
    # without provider I/O, so recovery must not charge a delivery attempt.
    fresh.lease_expires_at = now() - timedelta(seconds=1)
    await db.commit()
    async with sessions() as recovery:
        await worker._recover_expired(recovery)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.claim_token is None and fresh.lease_expires_at is None
    assert fresh.delivery_attempt_count == 0

    replacement = await worker.claim()
    assert replacement is not None
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_attempt_count == 0


async def test_delivery_max_one_never_repeats_provider_call(messaging_db, monkeypatch):
    db, sessions = messaging_db
    monkeypatch.setattr(settings, "MESSAGING_MAX_DELIVERY_ATTEMPTS", 1)
    link, _ = await seed_account(db)
    job = scheduled_job(link, status="ready_to_send")
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(worker, "record_send_result", AsyncMock())
    provider = AsyncMock(
        side_effect=DeliveryError("provider_rate_limited", retryable=True, retry_after_seconds=1)
    )
    monkeypatch.setattr(worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider))

    claim = await worker.claim()
    assert claim is not None
    await worker.process(object(), *claim)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert provider.await_count == 1
    assert fresh.status == "failed"
    assert fresh.delivery_attempt_count == 1
    assert await worker.claim() is None


async def test_exhausted_delivery_budget_terminalizes_at_fence(messaging_db, monkeypatch):
    db, sessions = messaging_db
    monkeypatch.setattr(settings, "MESSAGING_MAX_DELIVERY_ATTEMPTS", 1)
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="ready_to_send",
        delivery_attempt_count=1,
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    assert await worker._authorize_send(job.id, "token") is None

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == "attempts_exhausted"
    assert fresh.delivery_attempt_count == 1
    assert fresh.claim_token is None and fresh.lease_expires_at is None


def completed_run(
    *,
    status="completed",
    output="answer",
    version="version-1",
    user_id="user1",
    run_id="run-1",
):
    return SimpleNamespace(
        id=run_id,
        user_id=user_id,
        status=status,
        output_text=output,
        origin="messaging",
        prompt_version_id=version,
    )


async def test_reserved_run_without_row_is_safe_to_retry(messaging_db, monkeypatch):
    db, _sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="generating",
        ai_run_id="missing-run",
        ai_run_phase="reserved",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
        reply=None,
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(
        worker,
        "AiRunService",
        lambda _db: SimpleNamespace(
            repo=SimpleNamespace(get_run_for_user=AsyncMock(return_value=None))
        ),
    )

    assert await worker._resume_generation(db, job, link.user_id, "token") is None
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.ai_run_id == "missing-run"


async def test_ambiguous_missing_run_fails_closed(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="generating",
        ai_run_id="lost-run",
        ai_run_phase="reserved",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
        reply=None,
    )
    db.add(job)
    await db.commit()
    job.ai_run_phase = "completed"
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(
        worker,
        "AiRunService",
        lambda _db: SimpleNamespace(
            repo=SimpleNamespace(get_run_for_user=AsyncMock(return_value=None))
        ),
    )

    assert await worker._resume_generation(db, job, link.user_id, "token") is False
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed" and fresh.error == "ai_generation_uncertain"


async def test_prompt_version_mismatch_fails_closed(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="generating",
        ai_run_id="run-1",
        ai_run_phase="reserved",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
        reply=None,
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(
        worker,
        "AiRunService",
        lambda _db: SimpleNamespace(
            repo=SimpleNamespace(
                get_run_for_user=AsyncMock(return_value=completed_run(version="different-version"))
            )
        ),
    )

    assert await worker._resume_generation(db, job, link.user_id, "token") is False
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "failed" and fresh.error == "ai_run_mismatch"


async def test_completed_run_is_reused_after_generation_crash(messaging_db, monkeypatch):
    db, _sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="generating",
        ai_run_id="run-1",
        ai_run_phase="reserved",
        prompt_version_id="version-1",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
        reply=None,
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(
        worker,
        "AiRunService",
        lambda _db: SimpleNamespace(
            repo=SimpleNamespace(get_run_for_user=AsyncMock(return_value=completed_run()))
        ),
    )

    assert await worker._resume_generation(db, job, link.user_id, "token") is True
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.reply == "answer"
    assert fresh.ai_run_phase == "completed"
    assert fresh.prompt_version_id == "version-1"
