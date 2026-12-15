"""Persist exact model-request results without retaining database transactions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable

from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.ai.contracts import AiProviderRequest, AiProviderResponse
from backend.modules.meetings.analysis_contracts import MeetingAnalysis
from backend.modules.meetings.analysis_prompts import MEETING_ANALYSIS_PROMPT_VERSION


class AnalysisCheckpointGateway:
    def __init__(
        self,
        gateway,
        *,
        cached: dict,
        save: Callable[[str, dict], Awaitable[None]],
        policy: ProcessingPolicy,
        check: Callable[[], Awaitable[None]] | None = None,
    ):
        self.gateway, self.cached, self.save, self.policy = gateway, dict(cached), save, policy
        self.models, self.providers = gateway.models, gateway.providers
        self.check = check

    def select(self, *args, **kwargs):
        return self.gateway.select(*args, **kwargs)

    async def generate(self, request: AiProviderRequest) -> AiProviderResponse:
        if self.check is not None:
            await self.check()
        request = request.model_copy(
            update={
                "timeout_seconds": request.timeout_seconds
                or settings.MEETING_ANALYSIS_REQUEST_TIMEOUT_SECONDS,
                "metadata": {**request.metadata, "single_attempt": "true"},
            }
        )
        payload = request.model_dump(
            mode="json", exclude={"provider_request_id", "cancellation_event"}
        )
        key = hashlib.sha256(
            json.dumps(
                {
                    "request": payload,
                    "policy": self.policy.value,
                    "prompt_version": MEETING_ANALYSIS_PROMPT_VERSION,
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        ).hexdigest()
        if key in self.cached:
            return AiProviderResponse.model_validate(self.cached[key])
        response = await self.gateway.generate(request)
        MeetingAnalysis.model_validate(
            response.output_json
            if response.output_json is not None
            else json.loads(response.output_text)
        )
        value = response.model_dump(mode="json")
        await self.save(key, value)
        self.cached[key] = value
        return response
