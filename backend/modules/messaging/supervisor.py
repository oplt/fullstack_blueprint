"""Worker lifecycle: bounded tasks, periodic recovery, independent liveness and drain."""

import asyncio
import logging
import secrets
import signal
from collections.abc import Awaitable, Callable
from contextlib import suppress

import httpx
from sqlalchemy.exc import DBAPIError

from backend.core.config import settings

logger = logging.getLogger(__name__)


def observe(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("Messaging task failed (%s)", type(task.exception()).__name__)


async def heartbeat_loop(stopped: asyncio.Event, heartbeat: Callable[[], Awaitable[None]]):
    while not stopped.is_set():
        try:
            async with asyncio.timeout(5):
                await heartbeat()
        except TimeoutError:
            logger.warning("Messaging heartbeat timed out")
        with suppress(TimeoutError):
            await asyncio.wait_for(stopped.wait(), settings.MESSAGING_WORKER_HEARTBEAT_SECONDS)


async def fill(running: set, client, claim, process, stopped):
    while len(running) < settings.MESSAGING_WORKER_CONCURRENCY and not stopped.is_set():
        claimed = await claim()
        if not claimed:
            break
        task = asyncio.create_task(process(client, *claimed))
        running.add(task)
        task.add_done_callback(observe)


async def drain(running: set):
    if running:
        await asyncio.wait(running, timeout=30)
    for task in running:
        task.cancel()
    if running:
        await asyncio.gather(*running, return_exceptions=True)


async def supervise(*, claim, process, recover, cleanup, heartbeat):
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stopped.set)
    pulse = asyncio.create_task(heartbeat_loop(stopped, heartbeat))
    running: set[asyncio.Task] = set()
    next_cleanup = next_recovery = 0.0
    failures = 0
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.MESSAGING_SEND_TIMEOUT_SECONDS, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            while not stopped.is_set():
                running = {task for task in running if not task.done()}
                delay = settings.MESSAGING_WORKER_POLL_SECONDS
                try:
                    if loop.time() >= next_cleanup:
                        await cleanup()
                        next_cleanup = loop.time() + 3600
                    if loop.time() >= next_recovery:
                        await recover()
                        next_recovery = loop.time() + min(30, settings.MESSAGING_LEASE_SECONDS / 2)
                    await fill(running, client, claim, process, stopped)
                    failures = 0
                except DBAPIError:
                    failures += 1
                    delay = min(30, delay * 2 ** min(failures, 5)) + secrets.randbelow(1000) / 1000
                    logger.warning("Messaging database unavailable; retrying")
                with suppress(TimeoutError):
                    await asyncio.wait_for(stopped.wait(), delay)
    finally:
        stopped.set()
        pulse.cancel()
        await asyncio.gather(pulse, return_exceptions=True)
        await drain(running)
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(signum)
