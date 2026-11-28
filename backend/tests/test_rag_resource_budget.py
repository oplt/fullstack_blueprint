import asyncio

import pytest

from backend.core.config import settings
from backend.modules.rag.concurrency import resource_budget


@pytest.mark.asyncio
async def test_resource_budget_is_shared_across_requests(monkeypatch):
    monkeypatch.setattr(settings, "RAG_EMBEDDING_BATCH_CONCURRENCY", 2)
    active = peak = 0
    release = asyncio.Event()
    full = asyncio.Event()

    async def request():
        nonlocal active, peak
        async with resource_budget("embedding"):
            active += 1
            peak = max(peak, active)
            if active == 2:
                full.set()
            await release.wait()
            active -= 1

    tasks = [asyncio.create_task(request()) for _ in range(12)]
    try:
        async with asyncio.timeout(2):
            await full.wait()
        assert peak == 2
    finally:
        release.set()
        await asyncio.gather(*tasks)
    assert peak == 2 and active == 0
