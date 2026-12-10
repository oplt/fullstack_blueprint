import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from backend.modules.ai import evaluations
from backend.modules.ai.jobs import enqueue_evaluation_event, recover_evaluations
from backend.modules.ai.models import AiEvaluationRun, AiEvaluationRunItem
from backend.modules.ai.repository import MAX_EVALUATION_ATTEMPTS, AiRepository
from backend.modules.events.domain import DomainEvent
from backend.modules.events.models import OutboxEvent
from backend.modules.events.service import OutboxService
from sqlalchemy import func, select, update

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def _queued(db, user_id: str, dataset_id: str, version_id: str):
    run = await AiRepository(db).create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user_id,
        status="queued",
        total_cases=7,
        passed_cases=0,
        average_score=0,
    )
    await db.commit()
    return run


@pytest.mark.parametrize("missing", ["version", "template"])
async def test_prompt_failure_after_claim_marks_matching_run_failed(
    evaluation_db, monkeypatch, missing
):
    _, db, user, dataset_id, version_id, _ = evaluation_db
    run = await _queued(db, user.id, dataset_id, version_id)
    service = evaluations.AiEvaluationService(db)
    if missing == "version":
        monkeypatch.setattr(service.repo, "get_prompt_version", _none)
    else:
        monkeypatch.setattr(service.repo, "get_prompt_template_for_user", _none)
    payload = dict(
        evaluation_run_id=run.id,
        user_id=user.id,
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    with pytest.raises(ValueError, match="not found"):
        await service.execute_evaluation_run(**payload)
    await db.refresh(run)
    assert (run.status, run.execution_attempts) == ("failed", 1)
    assert run.completed_at is not None
    await service.execute_evaluation_run(**payload)
    await db.refresh(run)
    assert run.execution_attempts == 1


async def _none(*_args, **_kwargs):
    return None


async def test_mismatched_payload_does_not_claim_run(evaluation_db):
    _, db, user, dataset_id, version_id, _ = evaluation_db
    run = await _queued(db, user.id, dataset_id, version_id)
    run_id = run.id
    await evaluations.AiEvaluationService(db).execute_evaluation_run(
        evaluation_run_id=run_id,
        user_id="other-user",
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    await db.refresh(run)
    assert (run.status, run.execution_attempts) == ("queued", 0)
    await db.rollback()
    await evaluations.AiEvaluationService(db).execute_evaluation_run(
        evaluation_run_id=run_id,
        user_id="other-user",
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    assert not db.in_transaction()


async def test_heartbeat_renews_lease_during_long_case(evaluation_db, monkeypatch):
    assert hasattr(evaluations, "_EVALUATION_HEARTBEAT_SECONDS")
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
    monkeypatch.setattr(evaluations, "_EVALUATION_HEARTBEAT_SECONDS", 0.02)
    run = await _queued(db, user.id, dataset_id, version_id)
    entered, release = asyncio.Event(), asyncio.Event()
    service = evaluations.AiEvaluationService(db)

    async def blocked(**_kwargs):
        entered.set()
        await release.wait()

    monkeypatch.setattr(service, "_run_evaluation_cases", blocked)
    task = asyncio.create_task(
        service.execute_evaluation_run(
            evaluation_run_id=run.id,
            user_id=user.id,
            dataset_id=dataset_id,
            prompt_version_id=version_id,
        )
    )
    async with asyncio.timeout(3):
        await entered.wait()
        async with sessions() as observer:
            first = await observer.scalar(
                select(AiEvaluationRun.lease_expires_at).where(AiEvaluationRun.id == run.id)
            )
        await asyncio.sleep(0.08)
        async with sessions() as observer:
            renewed = await observer.scalar(
                select(AiEvaluationRun.lease_expires_at).where(AiEvaluationRun.id == run.id)
            )
            assert (
                await AiRepository(observer).claim_evaluation_run(run.id, owner="intruder") is False
            )
        release.set()
        await task
    assert isinstance(first, datetime) and isinstance(renewed, datetime)
    assert renewed > first
    await db.refresh(run)
    assert run.status == "completed"


async def test_heartbeat_owner_loss_cannot_finalize_run(evaluation_db, monkeypatch):
    assert hasattr(evaluations, "_EVALUATION_HEARTBEAT_SECONDS")
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
    monkeypatch.setattr(evaluations, "_EVALUATION_HEARTBEAT_SECONDS", 0.02)
    monkeypatch.setattr(evaluations.settings, "AI_EVALUATION_CONCURRENCY", 1)
    run = await _queued(db, user.id, dataset_id, version_id)
    entered = asyncio.Event()
    service = evaluations.AiEvaluationService(db)
    calls = 0

    async def blocked(*, case, ai_run_id, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            entered.set()
            await asyncio.Future()
        return evaluations._EvaluationCaseResult(case.id, ai_run_id, 1.0, True, "passed")

    monkeypatch.setattr(service, "_execute_evaluation_case", blocked)
    task = asyncio.create_task(
        service.execute_evaluation_run(
            evaluation_run_id=run.id,
            user_id=user.id,
            dataset_id=dataset_id,
            prompt_version_id=version_id,
        )
    )
    async with asyncio.timeout(3):
        await entered.wait()
        async with sessions.begin() as takeover:
            await takeover.execute(
                update(AiEvaluationRun)
                .where(AiEvaluationRun.id == run.id)
                .values(execution_owner="replacement")
            )
        with pytest.raises(ExceptionGroup) as failure:
            await task
        assert any(
            isinstance(error, evaluations.EvaluationLeaseLost) for error in failure.value.exceptions
        )
    await db.refresh(run)
    assert (run.status, run.execution_owner) == ("running", "replacement")
    count = await db.scalar(
        select(func.count())
        .select_from(AiEvaluationRunItem)
        .where(AiEvaluationRunItem.evaluation_run_id == run.id)
    )
    assert count == 0


@pytest.mark.parametrize("terminal", ["published", "dead_letter"])
async def test_old_queued_run_with_terminal_outbox_is_requeued_once(evaluation_db, terminal):
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
    run = await _queued(db, user.id, dataset_id, version_id)
    old = datetime.now(UTC) - timedelta(minutes=20)
    run.created_at = old
    await enqueue_evaluation_event(db, run)
    await db.flush()
    event = await db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id))
    event.status = terminal
    if terminal == "published":
        event.published_at = old
    else:
        event.updated_at = old
    await db.commit()

    async with sessions() as first, sessions() as second:
        await asyncio.gather(recover_evaluations(first), recover_evaluations(second))
    rows = list(await db.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id)))
    assert len(rows) == 2
    assert {row.status for row in rows} == {terminal, "pending"}
    assert len({row.dedupe_key for row in rows}) == 2
    await recover_evaluations(db)
    rows = list(await db.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id)))
    assert len(rows) == 2


async def test_recent_or_pending_outbox_is_not_repaired(evaluation_db):
    _, db, user, dataset_id, version_id, _ = evaluation_db
    old = datetime.now(UTC) - timedelta(minutes=20)
    run_ids = []
    for status in ("pending", "published"):
        run = await _queued(db, user.id, dataset_id, version_id)
        run_ids.append(run.id)
        run.created_at = old
        await enqueue_evaluation_event(db, run)
        await db.flush()
        event = await db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id))
        event.status = status
        if status == "published":
            event.published_at = datetime.now(UTC)
    await db.commit()
    await recover_evaluations(db)
    events = list(
        await db.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id.in_(run_ids)))
    )
    assert len(events) == 2


async def test_bounded_queued_repair_marks_run_failed(evaluation_db):
    _, db, user, dataset_id, version_id, _ = evaluation_db
    run = await _queued(db, user.id, dataset_id, version_id)
    old = datetime.now(UTC) - timedelta(minutes=20)
    run.created_at = old
    for attempt in range(MAX_EVALUATION_ATTEMPTS):
        row = await OutboxService(db).enqueue(
            DomainEvent(
                event_type="ai.evaluation.queued.v1",
                aggregate_type="ai_evaluation_run",
                aggregate_id=run.id,
                producer="ai",
                dedupe_key=f"evaluation:{run.id}:old:{attempt}",
                payload={
                    "evaluation_run_id": run.id,
                    "user_id": user.id,
                    "dataset_id": dataset_id,
                    "prompt_version_id": version_id,
                },
            )
        )
        row.status = "published"
        row.published_at = old + timedelta(seconds=attempt)
        row.created_at = old + timedelta(seconds=attempt)
    await db.commit()
    await recover_evaluations(db)
    await db.refresh(run)
    assert run.status == "failed"
    assert run.completed_at is not None
    rows = list(await db.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id)))
    assert len(rows) == MAX_EVALUATION_ATTEMPTS


async def test_pending_older_runs_do_not_hide_repair_candidate(evaluation_db):
    _, db, user, dataset_id, version_id, _ = evaluation_db
    old = datetime.now(UTC) - timedelta(minutes=20)
    db.add_all(
        [
            AiEvaluationRun(
                dataset_id=dataset_id,
                prompt_version_id=version_id,
                user_id=user.id,
                status="queued",
                created_at=old - timedelta(seconds=1),
            )
            for _ in range(100)
        ]
    )
    await db.commit()
    run = await _queued(db, user.id, dataset_id, version_id)
    run.created_at = old
    await enqueue_evaluation_event(db, run)
    event = await db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id))
    event.status = "published"
    event.published_at = old
    await db.commit()
    await recover_evaluations(db)
    rows = list(await db.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id == run.id)))
    assert len(rows) == 2
