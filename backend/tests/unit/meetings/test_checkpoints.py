"""Durable model checkpoints match exact inputs and policy across restarts."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderRequest,
    AiProviderResponse,
)
from backend.modules.ai.reliability import execute_provider_call
from backend.modules.meetings.checkpoints import AnalysisCheckpointGateway
from backend.modules.meetings.jobs import _retryable, _timed_out


@pytest.mark.asyncio
async def test_restart_reuses_exact_request_without_repeating_generation():
    cached = {}

    async def save(key, value):
        cached[key] = value

    provider = SimpleNamespace(
        generate=AsyncMock(
            return_value=AiProviderResponse(
                provider_key="test", model="test", output_json={"summary": "done"}
            )
        ),
        models=None,
        providers=None,
    )

    def request(text="evidence"):
        return AiProviderRequest(
            model="test", messages=[AiMessage(role=AiMessageRole.USER, content=text)]
        )

    await AnalysisCheckpointGateway(
        provider, cached={}, save=save, policy=ProcessingPolicy.LOCAL_ONLY
    ).generate(request())
    sent = provider.generate.await_args.args[0]
    assert sent.timeout_seconds == settings.MEETING_ANALYSIS_REQUEST_TIMEOUT_SECONDS
    assert sent.metadata["single_attempt"] == "true"
    resumed = AnalysisCheckpointGateway(
        provider, cached=cached, save=save, policy=ProcessingPolicy.LOCAL_ONLY
    )
    assert (await resumed.generate(request())).output_json == {"summary": "done"}
    assert provider.generate.await_count == 1
    await resumed.generate(request("changed evidence"))
    assert provider.generate.await_count == 2


@pytest.mark.asyncio
async def test_cached_checkpoint_still_rechecks_authorization():
    check = AsyncMock(side_effect=PermissionError("revoked"))
    provider = SimpleNamespace(models=None, providers=None, generate=AsyncMock())
    gateway = AnalysisCheckpointGateway(
        provider, cached={}, save=AsyncMock(), policy=ProcessingPolicy.LOCAL_ONLY, check=check
    )
    with pytest.raises(PermissionError):
        await gateway.generate(AiProviderRequest(model="test", messages=[]))
    provider.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_outer_deadline_remains_retryable_through_provider_wrapper():
    async def blocked():
        await asyncio.Event().wait()

    async def generate(_request):
        return await execute_provider_call(
            provider_key="deadline-test",
            model="test",
            operation=blocked,
            timeout_seconds=1,
            retry_attempts=1,
        )

    provider = SimpleNamespace(models=None, providers=None, generate=generate)
    gateway = AnalysisCheckpointGateway(
        provider, cached={}, save=AsyncMock(), policy=ProcessingPolicy.LOCAL_ONLY
    )
    with pytest.raises(TimeoutError) as error:
        await gateway.generate(AiProviderRequest(model="test", messages=[], timeout_seconds=0.01))
    assert _retryable(error.value)
    assert _timed_out(error.value)
