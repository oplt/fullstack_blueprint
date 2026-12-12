import asyncio
from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai import evaluations, jobs
from backend.modules.ai.contracts import AiProviderResponse, AiUsage
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.models import AiEvaluationRunItem, AiPromptVersion
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.runs import AiRunService, ResolvedPrompt
from backend.modules.ai.schemas import AiEvaluationRunItemResponse, AiEvaluationRunResponse
from sqlalchemy import select, update

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture(autouse=True)
def evaluation_limits(monkeypatch):
    monkeypatch.setattr(evaluations.settings, "AI_EVALUATION_CONCURRENCY", 1)
    monkeypatch.setattr(evaluations, "_EVALUATION_KEYSET_PAGE", 4)


@pytest.mark.connection_leaks
@pytest.mark.parametrize("evaluation_db", [1], indirect=True)
async def test_evaluation_releases_single_connection_for_external_waits(monkeypatch, evaluation_db):
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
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
    _, db, user, dataset_id, version_id, _ = evaluation_db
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
    _, db, user, dataset_id, version_id, _ = evaluation_db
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


@pytest.mark.asyncio
@pytest.mark.integration
async def test_database_connection_released_during_provider_call(evaluation_db):
    """The provider call must not hold a pooled connection or transaction."""
    sessions, db, user, _dataset_id, version_id, _ = evaluation_db
    repo = AiRepository(db)
    version = await repo.get_prompt_version(version_id)
    assert version is not None
    template = await repo.get_prompt_template_for_user(user.id, version.prompt_template_id)
    assert template is not None
    prompt = ResolvedPrompt.from_version(template, version)
    engine = sessions.kw["bind"]
    checked_out: list[int] = []

    async def generate(_request):
        checked_out.append(engine.sync_engine.pool.checkedout())
        # With pool_size=4, a leaked connection would not fail this query, but
        # checkedout()==0 proves the main session released it before the call.
        async with sessions() as probe:
            assert await probe.scalar(select(1)) == 1
        return AiProviderResponse(
            provider_key="local",
            model=prompt.model_name,
            output_text="ok",
            usage=AiUsage(input_tokens=1, output_tokens=1),
        )

    service = AiRunService(db)
    service.gateway = SimpleNamespace(generate=generate)
    result = await service.run_resolved_prompt(
        prompt,
        variables={},
        retrieval_query=None,
        document_ids=[],
        top_k=1,
        review_required=False,
    )

    assert checked_out == [0]
    assert result.status == "completed"
