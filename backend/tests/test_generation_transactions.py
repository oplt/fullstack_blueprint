from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.ai.runs import AiRunService


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["create_usage_record", "create_review"])
@pytest.mark.parametrize("commit", [True, False])
async def test_persistence_failure_is_not_reported_as_provider_failure(failure, commit):
    db = AsyncMock()
    service = AiRunService(db)
    service.repo = AsyncMock()
    service.gateway = AsyncMock()
    service.gateway.generate.return_value = AiProviderResponse(
        provider_key="local", model="test", output_text="answer"
    )
    run = SimpleNamespace(id="run", user_id="user", provider_key="local", model_name="test")
    recovered = SimpleNamespace(status="running")
    calls = 0

    async def lock(*_args):
        nonlocal calls
        calls += 1
        if calls == 1:
            return run
        db.rollback.assert_awaited_once()
        return recovered

    service.repo.lock_running_run.side_effect = lock
    getattr(service.repo, failure).side_effect = RuntimeError("private database details")
    version = SimpleNamespace(
        model_name="test",
        response_format="text",
        temperature=0,
        input_cost_per_million=0,
        output_cost_per_million=0,
    )
    with pytest.raises(HTTPException) as error:
        await service._finalize_run_generation(
            run=run,
            version=version,
            rendered_system_prompt="",
            rendered_user_prompt="test",
            review_required=True,
            commit=commit,
        )
    assert error.value.status_code == 500
    assert error.value.detail == "AI result persistence failed"
    service.gateway.generate.assert_awaited_once()
    if commit:
        assert recovered.status == "failed"
        assert recovered.error_message == "AI result persistence failed"
        assert db.commit.await_count == 2
    else:
        db.commit.assert_not_awaited()
        db.rollback.assert_not_awaited()
