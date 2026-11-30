from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from backend.modules.ai import evaluations
from backend.modules.ai.contracts import (
    AiProviderResponse,
)
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.repository import MAX_EVALUATION_ATTEMPTS, AiRepository
from sqlalchemy import text


def _alembic_head() -> str:
    backend_root = next(
        parent for parent in Path(__file__).resolve().parents if parent.name == "backend"
    )
    config = AlembicConfig(str(backend_root / "alembic.ini"))
    return ScriptDirectory.from_config(config).get_current_head()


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
async def test_database_schema_matches_alembic_head(evaluation_db):
    """The live schema must be at the repository head with eval constraints."""
    _, db, *_ = evaluation_db
    head = _alembic_head()
    current = await db.scalar(text("SELECT version_num FROM alembic_version"))
    assert current == head

    constraints = set(
        await db.scalars(
            text(
                "SELECT conname FROM pg_constraint WHERE conname IN "
                "('uq_ai_evaluation_run_item_case', 'ck_ai_evaluation_item_issue')"
            )
        )
    )
    assert constraints == {
        "uq_ai_evaluation_run_item_case",
        "ck_ai_evaluation_item_issue",
    }
    columns = set(
        await db.scalars(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'ai_evaluation_runs'"
            )
        )
    )
    assert {"lease_expires_at", "execution_owner", "execution_attempts"} <= columns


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
