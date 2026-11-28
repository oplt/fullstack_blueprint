from types import SimpleNamespace

import pytest

from backend.modules.ai.contracts import AiProviderRequest, AiTextDeltaEvent
from backend.modules.ai.errors import AiProviderError
from backend.modules.ai.streaming import AiStreamingService


@pytest.mark.asyncio
async def test_stream_without_terminal_is_failure_and_closes_provider():
    closed = []

    async def events(_request):
        try:
            yield AiTextDeltaEvent(run_id="run", sequence=1, delta="partial")
        finally:
            closed.append(True)

    provider = SimpleNamespace(key="test", stream_contract=events)
    with pytest.raises(AiProviderError, match="terminal"):
        async for _ in AiStreamingService().stream(
            provider, AiProviderRequest(model="test", messages=[])
        ):
            pass
    assert closed == [True]
