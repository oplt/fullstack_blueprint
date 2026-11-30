import asyncio

import pytest
from backend.modules.ai.models import (
    AiEvaluationCase,
    AiEvaluationDataset,
    AiEvaluationRun,
    AiEvaluationRunItem,
    AiPromptTemplate,
    AiPromptVersion,
    AiRun,
)
from backend.modules.ai.repository import AiRepository
from backend.modules.identity.models import User
from sqlalchemy import insert, select, text
from sqlalchemy.exc import IntegrityError

from alembic import command

pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]


async def seed_history(db) -> None:
    await db.execute(insert(User), {"id": "u", "email": "user@example.test", "password_hash": "x"})
    await db.execute(insert(AiEvaluationDataset).values(id="d", user_id="u", name="dataset"))
    await db.execute(insert(AiEvaluationCase), [{"id": c, "dataset_id": "d"} for c in ("a", "b")])
    await db.execute(insert(AiPromptTemplate).values(id="t", user_id="u", name="test", key="test"))
    await db.execute(
        insert(AiPromptVersion).values(
            id="v",
            prompt_template_id="t",
            version_number=1,
            model_name="m",
            user_prompt_template="p",
        )
    )
    await db.execute(
        insert(AiEvaluationRun).values(
            id="eval",
            dataset_id="d",
            prompt_version_id="v",
            user_id="u",
            status="running",
        )
    )
    for run in ("first", "second"):
        await db.execute(
            insert(AiRun).values(id=run, user_id="u", provider_key="local", model_name="m")
        )
    await db.commit()


def result_item(item: str, case: str, run: str) -> dict:
    return {
        "id": item,
        "evaluation_run_id": "eval",
        "evaluation_case_id": case,
        "ai_run_id": run,
        "score": 1.0,
        "passed": True,
        "notes": "Exact text match",
    }


async def test_fresh_schema_matches_models(migrated_db):
    """A fresh upgrade to head must leave no schema drift for autogenerate."""
    config, _ = migrated_db
    await asyncio.to_thread(command.check, config)


async def test_fresh_schema_supports_idempotent_results(migrated_db):
    _, db = migrated_db
    await seed_history(db)

    repo = AiRepository(db)
    batch = [result_item("first", "a", "first"), result_item("second", "b", "second")]
    assert len(await repo.create_evaluation_run_items_batch(batch)) == 2
    await db.commit()
    assert await repo.create_evaluation_run_items_batch(batch) == []
    await db.commit()

    summary = await repo.get_evaluation_run_by_id("eval")
    assert summary is not None
    assert (summary.attempted_cases, summary.successful_cases, summary.passed_cases) == (2, 2, 2)
    assert summary.average_score == 1.0
    items = await db.execute(select(AiEvaluationRunItem.id, AiEvaluationRunItem.ai_run_id))
    assert set(items) == {("first", "first"), ("second", "second")}


async def test_unique_constraint_rejects_duplicate_case(migrated_db):
    _, db = migrated_db
    await seed_history(db)
    await db.execute(insert(AiEvaluationRunItem).values(**result_item("first", "a", "first")))
    await db.commit()

    with pytest.raises(IntegrityError):
        await db.execute(insert(AiEvaluationRunItem).values(**result_item("dup", "a", "second")))
        await db.commit()
    await db.rollback()


async def test_schema_has_evaluation_columns_and_constraints(migrated_db):
    _, db = migrated_db
    run_columns = set(
        (
            await db.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'ai_evaluation_runs'"
                )
            )
        ).scalars()
    )
    assert {"attempted_cases", "errored_cases", "cancelled_cases"} <= run_columns

    item_columns = set(
        (
            await db.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'ai_evaluation_run_items'"
                )
            )
        ).scalars()
    )
    assert "execution_issue" in item_columns

    constraints = set(
        (
            await db.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE conname IN "
                    "('uq_ai_evaluation_run_item_case', 'ck_ai_evaluation_item_issue')"
                )
            )
        ).scalars()
    )
    assert constraints == {"uq_ai_evaluation_run_item_case", "ck_ai_evaluation_item_issue"}
