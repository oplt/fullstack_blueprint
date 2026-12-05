"""AI runs carry trusted tenant and effective processing-policy metadata."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy, current_policy, use_policy
from backend.modules.ai.contracts import AiProviderResponse, AiUsage
from backend.modules.ai.runs import AiRunService, ResolvedPrompt

pytestmark = pytest.mark.asyncio


async def test_run_resolved_prompt_propagates_trusted_tenant_and_policy():
    run = SimpleNamespace(
        id="run-1",
        user_id="owner-1",
        tenant_id="org-1",
        provider_key="openai_compatible",
        model_name="local",
        origin="messaging",
        prompt_version_id="version-1",
        status="running",
    )
    usage: dict = {}

    class Repository:
        async def create_run(self, **kwargs):
            run.tenant_id = kwargs["tenant_id"]
            return run

        async def lock_running_run(self, _user_id, _run_id):
            return run

        async def create_usage_record(self, **kwargs):
            usage.update(kwargs)

    class Gateway:
        request = None

        async def generate(self, request):
            self.request = request
            return AiProviderResponse(
                provider_key="openai_compatible",
                model="local",
                output_text="answer",
                usage=AiUsage(input_tokens=2, output_tokens=3),
                provider_request_id="provider-1",
            )

    db = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock(), flush=AsyncMock())
    service = AiRunService(db)
    service.repo = Repository()
    service.gateway = Gateway()
    prompt = ResolvedPrompt(
        user_id="owner-1",
        template_id="template-1",
        version_id="version-1",
        provider_key="openai_compatible",
        model_name="local",
        response_format="text",
        system_prompt="Be helpful.",
        user_prompt_template="{{user_message}}",
        temperature=0.2,
        input_cost_per_million=0,
        output_cost_per_million=0,
    )

    with use_policy(ProcessingPolicy.LOCAL_ONLY):
        result = await service.run_resolved_prompt(
            prompt,
            variables={"user_message": "hello"},
            retrieval_query=None,
            document_ids=[],
            top_k=1,
            review_required=False,
            commit=True,
            origin="messaging",
            tenant_id="org-1",
        )

    assert result.tenant_id == "org-1"
    assert service.gateway.request is not None
    metadata = service.gateway.request.metadata
    assert metadata["tenant_id"] == "org-1"
    assert metadata["processing_policy"] == ProcessingPolicy.LOCAL_ONLY.value
    assert metadata["owner_user_id"] == "owner-1"
    assert metadata["origin"] == "messaging"
    assert metadata["prompt_version_id"] == "version-1"
    assert usage["tenant_id"] == "org-1"


async def test_parallel_scoped_policy_contexts_do_not_leak():
    async def scoped(policy):
        with use_policy(policy):
            await asyncio.sleep(0)
            return current_policy()

    local, hybrid, cloud = await asyncio.gather(
        scoped(ProcessingPolicy.LOCAL_ONLY),
        scoped(ProcessingPolicy.HYBRID),
        scoped(ProcessingPolicy.CLOUD_ALLOWED),
    )

    assert local is ProcessingPolicy.LOCAL_ONLY
    assert hybrid is ProcessingPolicy.HYBRID
    assert cloud is ProcessingPolicy.CLOUD_ALLOWED
    assert current_policy() is ProcessingPolicy.CLOUD_ALLOWED
