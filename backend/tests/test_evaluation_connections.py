import asyncio
import os
from collections import Counter
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.core.db import session
from backend.modules.ai import evaluations, jobs
from backend.modules.ai.contracts import AiProviderResponse, AiUsage
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.models import (
    AiEvaluationCase,
    AiEvaluationDataset,
    AiEvaluationRunItem,
    AiPromptTemplate,
    AiPromptVersion,
)
from backend.modules.ai.runs import AiRunService
from backend.modules.ai.schemas import AiEvaluationRunItemResponse, AiEvaluationRunResponse
from backend.modules.identity.models import User

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def seed_evaluation(db, user_id):
    user = User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id)
    db.add(user)
    await db.flush()
    template = AiPromptTemplate(user_id=user_id, key="test", name="test")
    dataset = AiEvaluationDataset(user_id=user_id, name="test")
    db.add_all([template, dataset])
    await db.flush()
    version = AiPromptVersion(
        prompt_template_id=template.id,
        version_number=1,
        model_name="test-model",
        user_prompt_template="question",
        system_prompt="original",
    )
    db.add(version)
    for _ in range(7):
        db.add(AiEvaluationCase(dataset_id=dataset.id, expected_output_text="answer"))
    await db.commit()
    return user, dataset.id, version.id


@pytest_asyncio.fixture
async def evaluation_db(monkeypatch):
    url = make_url(os.environ["DATABASE_URL"])
    if url.port == 1 and url.database == "unused":
        pytest.skip("Requires migrated disposable PostgreSQL")
    engine = create_async_engine(url, pool_size=1, max_overflow=0, pool_timeout=1)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(session, "SessionLocal", sessions)
    monkeypatch.setattr(evaluations.settings, "AI_EVALUATION_CONCURRENCY", 1)
    monkeypatch.setattr(evaluations, "_EVALUATION_KEYSET_PAGE", 4)
    user_id = uuid4().hex
    try:
        async with sessions() as db:
            user, dataset_id, version_id = await seed_evaluation(db, user_id)
            yield sessions, db, user, dataset_id, version_id
    finally:
        try:
            async with sessions.begin() as cleanup:
                await cleanup.execute(delete(User).where(User.id == user_id))
        finally:
            await engine.dispose()


@pytest.mark.connection_leaks
async def test_evaluation_releases_single_connection_for_external_waits(monkeypatch, evaluation_db):
    sessions, db, user, dataset_id, version_id = evaluation_db
    user_id = user.id
    calls = []
    published = {}

    async def publish(**job):
        async with sessions() as probe:
            assert await probe.scalar(select(1)) == 1
        published.update(job)

    async def generate(_gateway, request):
        # The first page exceeds queue capacity. Borrow the only connection
        # during the provider wait and edit the version for *future* runs.
        if not calls:
            async with sessions.begin() as edit:
                await edit.execute(
                    update(AiPromptVersion)
                    .where(AiPromptVersion.id == version_id)
                    .values(system_prompt="edited")
                )
        calls.append((request.system_prompt, request.user_prompt))
        return AiProviderResponse(
            provider_key="local", model=request.model, output_text="answer", usage=AiUsage()
        )

    monkeypatch.setattr(jobs, "queue_evaluation_run", publish)
    monkeypatch.setattr(AiModelGateway, "generate", generate)

    service = evaluations.AiEvaluationService(db)
    run = await service.queue_evaluation(user, dataset_id, version_id)
    assert published == {}
    published = dict(
        evaluation_run_id=run.id,
        user_id=user_id,
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    await service.execute_evaluation_run(**published)
    await db.refresh(run)
    assert (run.status, run.passed_cases, run.average_score) == ("completed", 7, 1.0)
    assert calls == [("original", "question")] * 7


@pytest.mark.parametrize(
    ("outcomes", "status"),
    [
        (
            ["pass", "assertion", "early", "provider", "pass", "provider", "pass"],
            "partially_failed",
        ),
        (["provider"] * 7, "failed"),
        (["assertion"] * 7, "completed"),
    ],
)
async def test_case_outcomes(monkeypatch, evaluation_db, outcomes, status):
    passed = outcomes.count("pass")
    successful = passed + outcomes.count("assertion")
    errored = len(outcomes) - successful
    _, db, user, dataset_id, version_id = evaluation_db
    attempts = iter(outcomes)
    current = ""
    execute = AiRunService.run_resolved_prompt

    async def run_prompt(service, *args, **kwargs):
        nonlocal current
        current = next(attempts)
        if current == "early":
            raise OSError("internal details")
        return await execute(service, *args, **kwargs)

    async def generate(_gateway, request):
        if current == "provider":
            raise AiProviderError("unavailable", kind=AiErrorKind.TRANSIENT)
        output = "answer" if current == "pass" else "incorrect"
        return AiProviderResponse(provider_key="local", model=request.model, output_text=output)

    monkeypatch.setattr(AiRunService, "run_resolved_prompt", run_prompt)
    monkeypatch.setattr(AiModelGateway, "generate", generate)
    monkeypatch.setattr(jobs, "queue_evaluation_run", AsyncMock())
    service = evaluations.AiEvaluationService(db)
    run = await service.queue_evaluation(user, dataset_id, version_id)
    await service.execute_evaluation_run(
        evaluation_run_id=run.id,
        user_id=user.id,
        dataset_id=dataset_id,
        prompt_version_id=version_id,
    )
    await db.refresh(run)
    summary = AiEvaluationRunResponse.model_validate(run)
    assert (
        summary.status,
        summary.attempted_cases,
        summary.successful_cases,
        summary.errored_cases,
        summary.passed_cases,
        summary.cancelled_cases,
    ) == (status, len(outcomes), successful, errored, passed, 0)
    assert summary.average_score == round(passed / len(outcomes), 4)
    rows = await db.scalars(
        select(AiEvaluationRunItem).where(AiEvaluationRunItem.evaluation_run_id == run.id)
    )
    items = [AiEvaluationRunItemResponse.model_validate(row) for row in rows]
    assert Counter(item.outcome for item in items) == Counter(
        passed=passed, assertion_failed=successful - passed, errored=errored
    )
    assert sum(item.ai_run_id is None for item in items) == outcomes.count("early")
    assert sum(item.notes == "Provider error (transient)" for item in items) == outcomes.count(
        "provider"
    )


async def test_cancelled_run_flushes_finished_and_interrupted_attempts(monkeypatch, evaluation_db):
    _, db, user, dataset_id, version_id = evaluation_db
    waiting = asyncio.Event()
    calls = 0

    async def generate(_gateway, request):
        nonlocal calls
        calls += 1
        if calls == 2:
            waiting.set()
            await asyncio.Future()
        return AiProviderResponse(provider_key="local", model=request.model, output_text="answer")

    monkeypatch.setattr(jobs, "queue_evaluation_run", AsyncMock())
    monkeypatch.setattr(AiModelGateway, "generate", generate)
    service = evaluations.AiEvaluationService(db)
    run = await service.queue_evaluation(user, dataset_id, version_id)
    task = asyncio.create_task(
        service.execute_evaluation_run(
            evaluation_run_id=run.id,
            user_id=user.id,
            dataset_id=dataset_id,
            prompt_version_id=version_id,
        )
    )
    async with asyncio.timeout(5):
        await waiting.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    await db.refresh(run)
    assert (
        run.status,
        run.attempted_cases,
        run.passed_cases,
        run.cancelled_cases,
        run.errored_cases,
        run.average_score,
    ) == ("cancelled", 2, 1, 1, 0, 0.5)
    rows = list(
        await db.scalars(
            select(AiEvaluationRunItem).where(AiEvaluationRunItem.evaluation_run_id == run.id)
        )
    )
    assert {row.outcome for row in rows} == {"passed", "cancelled"}
    assert all(row.ai_run_id for row in rows)
