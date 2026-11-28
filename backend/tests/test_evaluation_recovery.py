# ruff: noqa: F811, PLC0415
from datetime import UTC, datetime, timedelta

import pytest

from backend.modules.ai.repository import AiRepository
from backend.tests.test_evaluation_execution import evaluation_db  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_expired_owner_cannot_finish_reclaimed_evaluation(evaluation_db):
    _, db, user, dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    run = await repo.create_evaluation_run(
        dataset_id=dataset_id, prompt_version_id=version_id, user_id=user.id, status="queued"
    )
    await db.commit()
    assert await repo.claim_evaluation_run(run.id, owner="first")
    await db.commit()
    assert not await repo.claim_evaluation_run(run.id, owner="second")
    run.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    assert await repo.claim_evaluation_run(run.id, owner="second")
    await db.commit()
    assert not await repo.owns_evaluation_run(run.id, "first")
    assert await repo.owns_evaluation_run(run.id, "second")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_usage_persistence_failure_records_failure_in_clean_transaction(
    evaluation_db, monkeypatch
):
    from fastapi import HTTPException
    from sqlalchemy import select, text

    from backend.modules.ai.contracts import AiProviderResponse
    from backend.modules.ai.gateway import AiModelGateway
    from backend.modules.ai.models import AiRun
    from backend.modules.ai.runs import AiRunService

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

    from sqlalchemy import func, select

    from backend.modules.ai.models import AiRun, AiUsageRecord
    from backend.modules.ai.streaming import AiStreamService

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
