"""A stale messaging worker cannot change a reclaimed or expired job."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.messaging import worker
from backend.modules.messaging.models import MessagingJob, now
from backend.modules.messaging.providers import DeliveryError
from backend.tests.factories.messaging import seed_account
from sqlalchemy import update

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def claimed_job(db, link, *, direction="inbound", text="/help", status="generating"):
    job = MessagingJob(
        id="claimed-job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider=link.provider,
        event_key="claimed-event",
        direction=direction,
        text=text,
        status=status,
        claim_token="old-claim",  # noqa: S106 - test fencing token
        lease_expires_at=now() + timedelta(minutes=1),
    )
    db.add(job)
    await db.commit()
    return job


@pytest.mark.parametrize(
    ("direction", "text"),
    [("outbound", "hello"), ("inbound", "/help"), ("inbound", "/status")],
)
async def test_generation_handoff_cannot_resurrect_cancelled_job(
    messaging_db, monkeypatch, direction, text
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await claimed_job(db, link, direction=direction, text=text)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    loaded = asyncio.Event()
    resume = asyncio.Event()
    original = worker._load_claimed

    async def pause_after_read(*args, **kwargs):
        result = await original(*args, **kwargs)
        loaded.set()
        await resume.wait()
        return result

    monkeypatch.setattr(worker, "_load_claimed", pause_after_read)
    task = asyncio.create_task(worker.generate("claimed-job", "old-claim"))
    await asyncio.wait_for(loaded.wait(), 3)
    try:
        async with sessions() as revoker:
            await revoker.execute(
                update(MessagingJob)
                .where(MessagingJob.id == "claimed-job")
                .values(status="cancelled", claim_token=None, lease_expires_at=None)
            )
            await revoker.commit()
    finally:
        resume.set()
    assert await asyncio.wait_for(task, 3) is False
    job = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert job.status == "cancelled" and job.claim_token is None


async def test_failed_ai_run_reset_cannot_clear_reclaimed_run(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link)
    job.ai_run_id = "old-run"
    job.prompt_version_id = "version-1"
    await db.commit()
    loaded = asyncio.Event()
    resume = asyncio.Event()

    async def read_run(_user_id, _run_id):
        loaded.set()
        await resume.wait()
        return SimpleNamespace(
            id="old-run",
            user_id=link.user_id,
            status="failed",
            output_text=None,
            origin="messaging",
            prompt_version_id="version-1",
        )

    monkeypatch.setattr(
        worker,
        "AiRunService",
        lambda _db: SimpleNamespace(repo=SimpleNamespace(get_run_for_user=read_run)),
    )
    async with sessions() as old_worker:
        old_job = await old_worker.get(MessagingJob, "claimed-job")
        task = asyncio.create_task(
            worker._resume_generation(old_worker, old_job, link.user_id, "old-claim")
        )
        await asyncio.wait_for(loaded.wait(), 3)
        try:
            async with sessions() as replacement:
                await replacement.execute(
                    update(MessagingJob)
                    .where(MessagingJob.id == "claimed-job")
                    .values(ai_run_id="new-run", claim_token="new-claim")  # noqa: S106 - test token
                )
                await replacement.commit()
        finally:
            resume.set()
        assert await asyncio.wait_for(task, 3) is False
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.ai_run_id == "new-run" and fresh.claim_token == "new-claim"  # noqa: S105


def configure_ai_generation(monkeypatch, *, pause_platform=None, pause_inference=None):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(worker, "endpoint_is_local", lambda _url: True)
    monkeypatch.setattr(worker, "ensure_text_allowed", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        worker,
        "messaging_prompt_snapshot",
        AsyncMock(
            return_value=SimpleNamespace(version_id="version-1", provider_key="openai_compatible")
        ),
    )

    class Platform:
        async def ensure_module_enabled(self, _module):
            if pause_platform:
                await pause_platform()

    async def run_prompt(*_args, **_kwargs):
        if pause_inference:
            await pause_inference()
        return SimpleNamespace(id="run-1", output_text="answer")

    inference = AsyncMock(side_effect=run_prompt)
    monkeypatch.setattr(worker, "PlatformConfigService", lambda _db: Platform())
    monkeypatch.setattr(
        worker, "AiRunService", lambda _db: SimpleNamespace(run_resolved_prompt=inference)
    )
    return inference


async def test_cancelled_claim_cannot_reserve_ai_run(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await claimed_job(db, link, text="/ask question")
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    reached = asyncio.Event()
    resume = asyncio.Event()

    async def pause():
        reached.set()
        await resume.wait()

    inference = configure_ai_generation(monkeypatch, pause_platform=pause)
    task = asyncio.create_task(worker.generate("claimed-job", "old-claim"))
    await asyncio.wait_for(reached.wait(), 3)
    try:
        async with sessions() as revoker:
            await revoker.execute(
                update(MessagingJob)
                .where(MessagingJob.id == "claimed-job")
                .values(
                    status="cancelled",
                    claim_token=None,
                    lease_expires_at=None,
                    ai_run_id="new-run",
                )
            )
            await revoker.commit()
    finally:
        resume.set()
    assert await asyncio.wait_for(task, 3) is False
    inference.assert_not_awaited()
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "cancelled" and fresh.ai_run_id == "new-run"


async def test_inference_completion_cannot_renew_expired_claim(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await claimed_job(db, link, text="/ask question")
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    reached = asyncio.Event()
    resume = asyncio.Event()

    async def pause():
        reached.set()
        await resume.wait()

    configure_ai_generation(monkeypatch, pause_inference=pause)
    task = asyncio.create_task(worker.generate("claimed-job", "old-claim"))
    await asyncio.wait_for(reached.wait(), 3)
    try:
        async with sessions() as recovery:
            await recovery.execute(
                update(MessagingJob)
                .where(MessagingJob.id == "claimed-job")
                .values(lease_expires_at=now() - timedelta(seconds=1))
            )
            await recovery.commit()
    finally:
        resume.set()
    assert await asyncio.wait_for(task, 3) is False
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "generating" and fresh.reply is None
    assert fresh.ai_run_id is not None


async def test_completed_run_cannot_advance_expired_claim(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link)
    job.ai_run_id = "run-1"
    job.prompt_version_id = "version-1"
    job.lease_expires_at = now() - timedelta(seconds=1)
    await db.commit()
    monkeypatch.setattr(
        worker,
        "AiRunService",
        lambda _db: SimpleNamespace(
            repo=SimpleNamespace(
                get_run_for_user=AsyncMock(
                    return_value=SimpleNamespace(
                        id="run-1",
                        user_id=link.user_id,
                        status="completed",
                        output_text="answer",
                        origin="messaging",
                        prompt_version_id="version-1",
                    )
                )
            )
        ),
    )
    async with sessions() as stale:
        loaded = await stale.get(MessagingJob, "claimed-job")
        assert await worker._resume_generation(stale, loaded, link.user_id, "old-claim") is False
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "generating" and fresh.reply is None


@pytest.mark.parametrize("failure", ["generation", "orphan"])
async def test_expired_claim_cannot_be_terminalized_by_old_worker(
    messaging_db, monkeypatch, failure
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link)
    job.lease_expires_at = now() - timedelta(seconds=1)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    if failure == "generation":
        await worker._fail_generation("claimed-job", "old-claim", "ai_timeout", retryable=True)
    else:
        await worker._fail_orphan("claimed-job", "old-claim", "channel_unavailable")

    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "generating" and fresh.claim_token == "old-claim"  # noqa: S105


async def test_queue_age_does_not_fail_live_claim_but_blocks_send(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link, direction="outbound", text="hello", status="ready_to_send")
    job.deadline_at = now() - timedelta(seconds=1)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    async with sessions() as recovery:
        await worker._recover_expired(recovery)
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "ready_to_send" and fresh.claim_token == "old-claim"  # noqa: S105
    assert await worker._authorize_send("claimed-job", "old-claim") is None
    provider_call = AsyncMock()
    monkeypatch.setattr(worker, "admit_send", AsyncMock())
    monkeypatch.setattr(
        worker, "get_adapter", lambda _provider: SimpleNamespace(send=provider_call)
    )
    await worker.send(object(), "claimed-job", "old-claim")
    provider_call.assert_not_awaited()
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "ready_to_send" and fresh.send_token is None
    fresh.lease_expires_at = now() - timedelta(seconds=1)
    await db.commit()
    async with sessions() as recovery:
        await worker._recover_expired(recovery)
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "failed" and fresh.error == "queue_age_exceeded"


async def test_claim_skips_expired_queue_age(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link, status="pending")
    job.claim_token = None
    job.lease_expires_at = None
    job.deadline_at = now() - timedelta(seconds=1)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    assert await worker.claim() is None
    async with sessions() as recovery:
        await worker._recover_expired(recovery)
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "failed" and fresh.error == "queue_age_exceeded"


async def test_pending_job_with_live_claim_is_not_reclaimed(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link, status="pending")
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    assert await worker.claim() is None
    job.lease_expires_at = now() - timedelta(seconds=1)
    await db.commit()
    async with sessions() as recovery:
        await worker._recover_expired(recovery)
    replacement = await worker.claim()
    assert replacement is not None and replacement[0] == job.id
    assert replacement[1] != "old-claim"


async def test_expired_delivery_claim_cannot_record_failure(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link, status="sending")
    job.send_token = "old-claim"  # noqa: S105 - test fencing token
    job.lease_expires_at = now() - timedelta(seconds=1)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._record_failure(job.id, "old-claim", DeliveryError("provider_failed"))

    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "sending" and fresh.error is None


@pytest.mark.parametrize("retryable", [False, True])
async def test_known_provider_failure_after_queue_deadline_is_recorded(
    messaging_db, monkeypatch, retryable
):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link, status="sending")
    job.send_token = "old-claim"  # noqa: S105 - test fencing token
    job.deadline_at = now() - timedelta(seconds=1)
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)

    await worker._record_failure(
        job.id, "old-claim", DeliveryError("provider_rejected", retryable=retryable)
    )

    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "failed" and fresh.claim_token is None
    assert fresh.error == ("queue_age_exceeded" if retryable else "provider_rejected")


async def test_completed_run_cannot_overwrite_reclaimed_claim(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    job = await claimed_job(db, link)
    job.ai_run_id = "old-run"
    job.prompt_version_id = "version-1"
    await db.commit()
    loaded = asyncio.Event()
    resume = asyncio.Event()

    async def read_run(_user_id, _run_id):
        loaded.set()
        await resume.wait()
        return SimpleNamespace(
            id="old-run",
            user_id=link.user_id,
            status="completed",
            output_text="answer",
            origin="messaging",
            prompt_version_id="version-1",
        )

    monkeypatch.setattr(
        worker,
        "AiRunService",
        lambda _db: SimpleNamespace(repo=SimpleNamespace(get_run_for_user=read_run)),
    )
    async with sessions() as stale:
        stale_job = await stale.get(MessagingJob, "claimed-job")
        task = asyncio.create_task(
            worker._resume_generation(stale, stale_job, link.user_id, "old-claim")
        )
        await asyncio.wait_for(loaded.wait(), 3)
        try:
            async with sessions() as replacement:
                await replacement.execute(
                    update(MessagingJob)
                    .where(MessagingJob.id == "claimed-job")
                    .values(
                        ai_run_id="new-run",
                        claim_token="new-claim",  # noqa: S106 - test token
                        lease_expires_at=now() + timedelta(minutes=1),
                    )
                )
                await replacement.commit()
        finally:
            resume.set()
        assert await asyncio.wait_for(task, 3) is False
    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.ai_run_id == "new-run"
    assert fresh.claim_token == "new-claim"  # noqa: S105 - test token
    assert fresh.status == "generating" and fresh.reply is None


async def test_stale_worker_cannot_terminalize_reclaimed_job(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await claimed_job(db, link)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    async with sessions() as replacement:
        await replacement.execute(
            update(MessagingJob)
            .where(MessagingJob.id == "claimed-job")
            .values(
                ai_run_id="new-run",
                claim_token="new-claim",  # noqa: S106 - test token
                lease_expires_at=now() + timedelta(minutes=1),
            )
        )
        await replacement.commit()

    await worker._fail_generation("claimed-job", "old-claim", "ai_timeout", retryable=False)

    fresh = await db.get(MessagingJob, "claimed-job", populate_existing=True)
    assert fresh.status == "generating"
    assert fresh.claim_token == "new-claim"  # noqa: S105 - test token
    assert fresh.ai_run_id == "new-run"
    assert fresh.error is None
