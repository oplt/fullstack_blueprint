from __future__ import annotations

from types import SimpleNamespace

import pytest
from backend.modules.ai.contracts import (
    AiProviderResponse,
    AiRunCompletedEvent,
)
from backend.modules.ai.errors import AiProviderError
from backend.modules.ai.streaming import AiStreamingService


@pytest.mark.asyncio
async def test_stream_rejects_events_after_terminal_completion():
    """A duplicate terminal event is a protocol error, not a second completion."""

    class DuplicateTerminalProvider:
        key = "local"

        async def stream_contract(self, request):
            response = AiProviderResponse(
                provider_key="local", model=request.model, output_text="answer"
            )
            yield AiRunCompletedEvent(run_id="run-1", sequence=1, response=response)
            yield AiRunCompletedEvent(run_id="run-1", sequence=2, response=response)

    stream = AiStreamingService(heartbeat_seconds=60).stream(
        DuplicateTerminalProvider(),
        SimpleNamespace(model="test", max_output_tokens=10, timeout_seconds=5),
    )
    with pytest.raises(AiProviderError, match="after terminal"):
        async for _event in stream:
            pass
