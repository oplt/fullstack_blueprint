"""Losing the worker lease cancels in-flight analysis and cleans up heartbeat."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from backend.modules.meetings import leases


class Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_lost_lease_cancels_inflight_analysis(monkeypatch):
    monkeypatch.setattr(
        leases.MeetingsRepository, "renew_analysis_lease", AsyncMock(return_value=False)
    )
    with pytest.raises(asyncio.CancelledError):
        async with leases.maintain_analysis_lease("run", 1, session_factory=Session):
            await asyncio.Event().wait()
