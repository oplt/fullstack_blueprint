from __future__ import annotations

import asyncio

import pytest
from backend.modules.ai.repository import AiRepository


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_evaluation_claims_have_exactly_one_winner(evaluation_db):
    """Two workers racing for the same queued run must not both execute it."""
    sessions, db, user, dataset_id, version_id, _ = evaluation_db
    run = await AiRepository(db).create_evaluation_run(
        dataset_id=dataset_id,
        prompt_version_id=version_id,
        user_id=user.id,
        status="queued",
        total_cases=7,
        passed_cases=0,
        average_score=0,
    )
    await db.commit()
    run_id = run.id

    async def claim() -> bool:
        async with sessions() as competing:
            won = await AiRepository(competing).claim_evaluation_run(run_id)
            await competing.commit()
            return won

    outcomes = await asyncio.gather(claim(), claim())
    assert sorted(outcomes) == [False, True]
    await db.refresh(run)
    assert run.status == "running"
