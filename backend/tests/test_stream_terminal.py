from types import SimpleNamespace

import pytest

from backend.modules.ai.contracts import AiProviderRequest, AiTextDeltaEvent
from backend.modules.ai.errors import AiProviderError
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.streaming import AiStreamingService


@pytest.mark.asyncio
@pytest.mark.parametrize("through_gateway", [False, True])
async def test_early_close_immediately_closes_provider(through_gateway, monkeypatch):
    closed = []

    async def events(_request):
        try:
            yield AiTextDeltaEvent(run_id="run", sequence=1, delta="partial")
        finally:
            closed.append(True)

    provider = SimpleNamespace(key="test", stream_contract=events)
    request = AiProviderRequest(model="test", messages=[])
    if through_gateway:
        gateway = AiModelGateway()
        monkeypatch.setattr(gateway, "select", lambda *_args, **_kwargs: (provider, None, "test"))
        stream = gateway.stream(request)
    else:
        stream = AiStreamingService().stream(provider, request)
    await anext(stream)
    await stream.aclose()
    assert closed == [True]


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
