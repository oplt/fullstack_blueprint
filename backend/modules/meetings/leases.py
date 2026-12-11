"""Keep worker leases alive using short, independent transactions."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from backend.core.config import settings
from backend.modules.meetings.repository import MeetingsRepository

logger = logging.getLogger(__name__)


@asynccontextmanager
async def maintain_analysis_lease(run_id: str, fencing_token: int, *, session_factory):
    owner = asyncio.current_task()
    if owner is None:
        raise RuntimeError("Meeting lease requires an asyncio task")

    async def pulse():
        try:
            while True:
                async with session_factory() as db:
                    valid = await MeetingsRepository(db).renew_analysis_lease(
                        run_id,
                        fencing_token=fencing_token,
                        lease_seconds=settings.MEETING_ANALYSIS_LEASE_SECONDS,
                    )
                    await db.commit()
                if not valid:
                    owner.cancel()
                    return
                await asyncio.sleep(settings.MEETING_ANALYSIS_LEASE_SECONDS / 3)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Meeting lease renewal unavailable run=%s", run_id)
            owner.cancel()

    heartbeat = asyncio.create_task(pulse())
    try:
        yield
    finally:
        heartbeat.cancel()
        await asyncio.gather(heartbeat, return_exceptions=True)
