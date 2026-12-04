"""P1-02: split generation/delivery budgets, deadlines and AI run recovery."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.messaging import worker
from backend.modules.messaging.models import MessagingJob, now
from backend.modules.messaging.providers import DeliveryError
from backend.tests.factories.messaging import seed_account

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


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
    assert fresh.delivery_attempt_count == 1


async def test_completed_generation_at_final_attempt_recovers_for_delivery(
    messaging_db, monkeypatch
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = scheduled_job(
        link,
        status="generating",
        generation_attempt_count=settings.MESSAGING_MAX_ATTEMPTS,
        delivery_attempt_count=0,
        reply="answer",
        ai_run_id="run-1",
        ai_run_phase="completed",
        claim_token="token",  # noqa: S106 - test fencing token
        lease_expires_at=now() - timedelta(seconds=1),
    )
    db.add(job)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    async with sessions() as recovery:
        await worker._recover_expired(recovery)

    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.generation_attempt_count == settings.MESSAGING_MAX_ATTEMPTS
    assert fresh.delivery_attempt_count == 0
    claimed = await worker.claim()
    assert claimed is not None
    fresh = await db.get(MessagingJob, job.id, populate_existing=True)
    assert fresh.delivery_attempt_count == 1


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
    assert fresh.delivery_attempt_count == 1
    assert fresh.admission_deferrals == 1


def completed_run(*, status="completed", output="answer", version="version-1"):
    return SimpleNamespace(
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
