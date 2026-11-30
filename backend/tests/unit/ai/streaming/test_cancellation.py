from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from backend.modules.ai.contracts import (
    AiTextDeltaEvent,
)
from backend.modules.ai.streaming import AiStreamingService


@pytest.mark.asyncio
async def test_stream_cancellation_closes_provider_iterator():
    """Cancelling the consumer must close and cancel the provider stream."""

    class BlockingProvider:
        key = "local"
        closed = asyncio.Event()

        async def stream_contract(self, _request):
            try:
                yield AiTextDeltaEvent(run_id="run-1", sequence=1, delta="a")
                await asyncio.Future()
            finally:
                BlockingProvider.closed.set()

    started = asyncio.Event()

    async def consume():
        stream = AiStreamingService(heartbeat_seconds=60).stream(
            BlockingProvider(),
            SimpleNamespace(model="test", max_output_tokens=10, timeout_seconds=5),
        )
        async for _event in stream:
            started.set()
            await asyncio.Future()

    task = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(BlockingProvider.closed.wait(), timeout=3)
