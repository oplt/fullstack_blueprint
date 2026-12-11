"""Worker lifecycle: bounded tasks, periodic recovery, independent liveness and drain."""

import asyncio
import logging
import secrets
import signal
from collections.abc import Awaitable, Callable
from contextlib import suppress
from contextvars import copy_context
from dataclasses import dataclass

import httpx
from sqlalchemy.exc import DBAPIError

from backend.core.config import settings
from backend.core.observability.logging import normalize_correlation_id, set_correlation_id

logger = logging.getLogger(__name__)

WORKER_DRAIN_SECONDS = 30.0
CANCELLATION_GRACE_SECONDS = 5.0
MAINTENANCE_RETRY_BASE_SECONDS = 5.0
MAINTENANCE_RETRY_MAX_SECONDS = 60.0
CLEANUP_INTERVAL_SECONDS = 3600.0
MAX_IDLE_POLL_SECONDS = 5.0


def observe(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        error = task.exception()
        logger.error(
            "messaging_job_failed",
            extra={
                "event": "messaging_job_failed",
                "operation": "messaging_process",
                "outcome": "failure",
                "task_id": task.get_name(),
                "error_type": type(error).__name__,
            },
            exc_info=(type(error), error, error.__traceback__) if error is not None else None,
        )


def _retry_delay(failures: int) -> float:
    exponent = max(0, min(failures - 1, 5))
    base = min(
        MAINTENANCE_RETRY_MAX_SECONDS,
        MAINTENANCE_RETRY_BASE_SECONDS * (2**exponent),
    )
    return base + secrets.randbelow(1000) / 1000


async def heartbeat_loop(stopped: asyncio.Event, heartbeat: Callable[[], Awaitable[None]]):
    while not stopped.is_set():
        try:
            async with asyncio.timeout(5):
                await heartbeat()
        except TimeoutError:
            logger.warning("Messaging heartbeat timed out")
        with suppress(TimeoutError):
            await asyncio.wait_for(stopped.wait(), settings.MESSAGING_WORKER_HEARTBEAT_SECONDS)


async def supervised_loop(
    name: str,
    loop_factory: Callable[[asyncio.Event], Awaitable[None]],
    stopped: asyncio.Event,
) -> None:
    """Keep an independent lifecycle loop running after unexpected failures."""
    while not stopped.is_set():
        try:
            await loop_factory(stopped)
            return
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Messaging %s loop crashed; restarting", name)
            with suppress(TimeoutError):
                await asyncio.wait_for(stopped.wait(), MAINTENANCE_RETRY_BASE_SECONDS)


@dataclass
class MaintenanceState:
    interval: float
    next_at: float = 0.0
    last_success: float | None = None
    failures: int = 0


async def maintenance_loop(
    name: str,
    stopped: asyncio.Event,
    run: Callable[[], Awaitable[None]],
    state: MaintenanceState,
) -> None:
    """Run recovery/cleanup without blocking intake, with independent backoff."""
    loop = asyncio.get_running_loop()
    while not stopped.is_set():
        now = loop.time()
        if now >= state.next_at:
            try:
                await run()
            except asyncio.CancelledError:
                raise
            except Exception:
                state.failures += 1
                delay = _retry_delay(state.failures)
                state.next_at = loop.time() + delay
                logger.exception("Messaging %s maintenance failed; retrying in %.1fs", name, delay)
            else:
                state.failures = 0
                state.last_success = loop.time()
                state.next_at = loop.time() + state.interval
                logger.debug("Messaging %s maintenance completed", name)
        timeout = max(0.05, state.next_at - loop.time())
        with suppress(TimeoutError):
            await asyncio.wait_for(stopped.wait(), timeout)


async def fill(running: set, client, claim, process, stopped, slot_freed: asyncio.Event) -> bool:
    """Claim until every worker slot is used. Returns whether any work started."""
    started = False
    while len(running) < settings.MESSAGING_WORKER_CONCURRENCY and not stopped.is_set():
        claimed = await claim()
        if not claimed:
            break
        started = True
        context = copy_context()
        context.run(set_correlation_id, normalize_correlation_id(claimed[0]))
        task = asyncio.create_task(process(client, *claimed), name=claimed[0], context=context)
        running.add(task)

        def done(finished: asyncio.Task) -> None:
            running.discard(finished)
            observe(finished)
            slot_freed.set()

        task.add_done_callback(done, context=context)
    return started


async def drain(running: set):
    """Stop claiming and let in-flight work finish while the HTTP client is open."""
    pending = set(running)
    if pending:
        _, pending = await asyncio.wait(pending, timeout=WORKER_DRAIN_SECONDS)
    for task in pending:
        task.cancel()
    if pending:
        _, stuck = await asyncio.wait(pending, timeout=CANCELLATION_GRACE_SECONDS)
        if stuck:
            logger.error("Messaging tasks ignored cancellation during drain")


async def _wait_for_work(stopped: asyncio.Event, slot_freed: asyncio.Event, delay: float) -> None:
    waiters = {
        asyncio.create_task(stopped.wait()),
        asyncio.create_task(slot_freed.wait()),
    }
    try:
        await asyncio.wait(waiters, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)


async def claim_loop(client, claim, process, stopped, running: set) -> None:
    slot_freed = asyncio.Event()
    failures = 0
    idle_delay = settings.MESSAGING_WORKER_POLL_SECONDS
    while not stopped.is_set():
        slot_freed.clear()
        delay = idle_delay
        try:
            started = await fill(running, client, claim, process, stopped, slot_freed)
            failures = 0
            if started:
                idle_delay = settings.MESSAGING_WORKER_POLL_SECONDS
            else:
                idle_delay = min(
                    max(settings.MESSAGING_WORKER_POLL_SECONDS, idle_delay * 1.5),
                    MAX_IDLE_POLL_SECONDS,
                )
        except DBAPIError:
            failures += 1
            delay = (
                min(
                    30.0,
                    settings.MESSAGING_WORKER_POLL_SECONDS * 2 ** min(failures, 5),
                )
                + secrets.randbelow(1000) / 1000
            )
            logger.warning("Messaging database unavailable; retrying")
        await _wait_for_work(stopped, slot_freed, delay)


async def supervise(*, claim, process, recover, cleanup, heartbeat):
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stopped.set)
    pulse = asyncio.create_task(
        supervised_loop("heartbeat", lambda s: heartbeat_loop(s, heartbeat), stopped)
    )
    recovery = asyncio.create_task(
        maintenance_loop(
            "recovery",
            stopped,
            recover,
            MaintenanceState(interval=min(30.0, settings.MESSAGING_LEASE_SECONDS / 2)),
        )
    )
    cleanup_task = asyncio.create_task(
        maintenance_loop(
            "cleanup",
            stopped,
            cleanup,
            MaintenanceState(interval=CLEANUP_INTERVAL_SECONDS),
        )
    )
    running: set[asyncio.Task] = set()
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(settings.MESSAGING_SEND_TIMEOUT_SECONDS, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            try:
                await claim_loop(client, claim, process, stopped, running)
            finally:
                stopped.set()
                # The client must stay open until every delivery task finishes
                # or is cancelled; closing it earlier breaks graceful shutdown.
                await drain(running)
    finally:
        stopped.set()
        for task in (pulse, recovery, cleanup_task):
            task.cancel()
        await asyncio.gather(pulse, recovery, cleanup_task, return_exceptions=True)
        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(signum)
