"""Hierarchical reduction preserves long summaries before output validation."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.meetings.analysis_contracts import MeetingAnalysis
from backend.modules.meetings.reduction import reduce_parts


@pytest.mark.asyncio
async def test_long_chunk_summaries_reach_reducer_without_truncation():
    gateway = SimpleNamespace(
        generate=AsyncMock(
            return_value=AiProviderResponse(
                provider_key="test", model="test", output_json={"summary": "Combined minutes"}
            )
        )
    )
    result = await reduce_parts(
        [MeetingAnalysis(summary="a" * 5000), MeetingAnalysis(summary="b" * 5000)],
        gateway=gateway,
        model="test",
        provider_key="test",
        segments=[],
        max_tokens=8000,
        max_output_tokens=2000,
    )
    payload = json.loads(gateway.generate.await_args.args[0].messages[-1].content)
    assert payload["analyses"][0]["summary"] == "a" * 5000
    assert payload["analyses"][1]["summary"] == "b" * 5000
    assert result.summary == "Combined minutes"
