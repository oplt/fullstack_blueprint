# ruff: noqa: PLC0415
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from backend.modules.ai import evaluations
from backend.modules.ai.contracts import (
    AiProviderResponse,
)
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.repository import MAX_EVALUATION_ATTEMPTS, AiRepository


async def _new_run(
    repo: AiRepository,
    *,
    user_id: str,
    dataset_id: str,
    version_id: str,
    status: str = "queued",
    total_cases: int = 0,
    **extra,
):
    return await repo.create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user_id,
        status=status,
        total_cases=total_cases,
        passed_cases=0,
        average_score=0,
        **extra,
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_redelivered_running_evaluation_is_not_reexecuted(evaluation_db, monkeypatch):
    """A redelivered task cannot reclaim an already-running execution."""
    _, db, user, dataset_id, version_id, _ = evaluation_db
    run = await AiRepository(db).create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user.id,
        status="running",
        total_cases=7,
        passed_cases=0,
        average_score=0,
    )
    await db.commit()
    calls: list = []

    async def generate(_gateway, request):
        calls.append(request)
        return AiProviderResponse(provider_key="local", model=request.model, output_text="answer")

    monkeypatch.setattr(AiModelGateway, "generate", generate)
    await evaluations.AiEvaluationService(db).execute_evaluation_run(
        evaluation_run_id=run.id,
        user_id=user.id,
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    assert calls == []
    await db.refresh(run)
    assert run.status == "running"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_worker_crash_recovery_reclaims_only_expired_leases(evaluation_db):
    """A dead worker's expired lease is reclaimable; a live lease is not."""
    _, db, user, dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    now = datetime.now(UTC)
    expired = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        execution_owner="dead-worker",
        lease_expires_at=now - timedelta(seconds=30),
        execution_attempts=1,
    )
    alive = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        execution_owner="live-worker",
        lease_expires_at=now + timedelta(minutes=5),
        execution_attempts=1,
    )
    await db.commit()

    assert await repo.claim_evaluation_run(expired.id, owner="recovered") is True
    await db.commit()
    assert await repo.claim_evaluation_run(alive.id, owner="intruder") is False
    await db.commit()

    recovered = await repo.get_evaluation_run_by_id(expired.id)
    assert recovered is not None
    assert (recovered.status, recovered.execution_owner, recovered.execution_attempts) == (
        "running",
        "recovered",
        2,
    )
    assert await repo.owns_evaluation_run(expired.id, "dead-worker") is False
    assert await repo.owns_evaluation_run(expired.id, "recovered") is True

    maxed = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        execution_owner="old",
        lease_expires_at=now - timedelta(seconds=30),
        execution_attempts=MAX_EVALUATION_ATTEMPTS,
    )
    await db.commit()
    assert await repo.claim_evaluation_run(maxed.id, owner="too-late") is False


@pytest.mark.asyncio
@pytest.mark.integration
async def test_retry_resumes_only_unprocessed_cases(evaluation_db):
    """Resumption must skip cases that already have durable outcomes."""
    _, db, user, dataset_id, version_id, case_ids = evaluation_db
    repo = AiRepository(db)
    run = await _new_run(
        repo,
        user_id=user.id,
        dataset_id=dataset_id,
        version_id=version_id,
        status="running",
        total_cases=len(case_ids),
        execution_owner="crashed",
        lease_expires_at=datetime.now(UTC) - timedelta(seconds=30),
        execution_attempts=1,
    )
    await repo.create_evaluation_run_items_batch(
        [
            {
                "evaluation_run_id": run.id,
                "evaluation_case_id": case_ids[0],
                "ai_run_id": None,
                "score": 0.0,
                "passed": False,
                "notes": "errored earlier",
                "execution_issue": "errored",
            },
            {
                "evaluation_run_id": run.id,
                "evaluation_case_id": case_ids[1],
                "ai_run_id": None,
                "score": 0.0,
                "passed": False,
                "notes": "cancelled earlier",
                "execution_issue": "cancelled",
            },
        ]
    )
    await db.commit()

    remaining = await repo.list_dataset_cases_keyset(
        dataset_id, limit=200, evaluation_run_id=run.id
    )
    assert {case.id for case in remaining} == set(case_ids[2:])
    assert await repo.claim_evaluation_run(run.id, owner="resumed") is True
    await db.commit()
    resumed = await repo.get_evaluation_run_by_id(run.id)
    assert resumed is not None
    assert resumed.execution_attempts == 2
    assert resumed.execution_owner == "resumed"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_usage_persistence_failure_records_failure_in_clean_transaction(
    evaluation_db, monkeypatch
):
    from backend.modules.ai.contracts import AiProviderResponse
    from backend.modules.ai.gateway import AiModelGateway
    from backend.modules.ai.models import AiRun
    from backend.modules.ai.runs import AiRunService
    from fastapi import HTTPException
    from sqlalchemy import select, text

    _, db, user, _, version_id, _ = evaluation_db

    async def generate(_gateway, request):
        return AiProviderResponse(provider_key="local", model=request.model, output_text="answer")

    async def broken_usage(repo, **_kwargs):
        await repo.db.execute(text("SELECT * FROM deliberately_missing_usage_table"))

    monkeypatch.setattr(AiModelGateway, "generate", generate)
    monkeypatch.setattr(AiRepository, "create_usage_record", broken_usage)
    user_id = user.id
    with pytest.raises(HTTPException):
        await AiRunService(db).run_prompt(
            user,
            prompt_template_key=None,
            prompt_version_id=version_id,
            variables={},
            retrieval_query=None,
            document_ids=[],
            top_k=4,
            review_required=True,
        )
    run = await db.scalar(select(AiRun).where(AiRun.user_id == user_id))
    assert run.status == "failed"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_stream_terminal_is_idempotent_and_disconnect_cannot_cancel_success(evaluation_db):
    import asyncio

    from backend.modules.ai.models import AiRun, AiUsageRecord
    from backend.modules.ai.streaming import AiStreamService
    from sqlalchemy import func, select

    _, db, user, _, _, _ = evaluation_db
    service = AiStreamService(db)
    run = await service.create_run(
        user,
        provider_key="local",
        model_name="test",
        response_format="text",
        system_prompt="",
        user_prompt="test",
    )
    payload = dict(output_text="answer", input_tokens=1, output_tokens=2, provider_request_id=None)
    await asyncio.gather(service.complete_run(run, **payload), service.complete_run(run, **payload))
    await service.complete_run(run, **payload, status="cancelled")
    persisted = await db.get(AiRun, run.id, populate_existing=True)
    assert persisted.status == "completed"
    assert (
        await db.scalar(
            select(func.count()).select_from(AiUsageRecord).where(AiUsageRecord.run_id == run.id)
        )
        == 1
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_recovery_skips_persisted_results_and_new_dataset_cases(evaluation_db, monkeypatch):
    from backend.modules.ai.contracts import AiProviderResponse
    from backend.modules.ai.evaluations import AiEvaluationService
    from backend.modules.ai.gateway import AiModelGateway
    from backend.modules.ai.models import AiEvaluationCase

    _, db, user, dataset_id, version_id, _ = evaluation_db
    calls = []

    async def generate(_gateway, request):
        calls.append(request)
        return AiProviderResponse(provider_key="local", model=request.model, output_text="answer")

    monkeypatch.setattr(AiModelGateway, "generate", generate)
    service = AiEvaluationService(db)
    run = await service.queue_evaluation(user, dataset_id, version_id)
    db.add(AiEvaluationCase(dataset_id=dataset_id, expected_output_text="answer"))
    await db.commit()
    payload = dict(
        evaluation_run_id=run.id,
        user_id=user.id,
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    await service.execute_evaluation_run(**payload)
    await db.refresh(run)
    assert len(calls) == run.attempted_cases == 7
    run.status = "running"
    run.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    await service.execute_evaluation_run(**payload)
    await db.refresh(run)
    assert len(calls) == run.attempted_cases == 7
    assert run.status == "completed" and run.execution_attempts == 2
