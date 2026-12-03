"""Per-worker-loop provider ownership, single-flight initialization and I/O budget."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import asdict
from typing import Any, Literal

from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.provider_config import oss_mem0_config
from backend.modules.memory.provider_contract import (
    MemoryAdapter,
    MemoryProviderUnavailableError,
    classify_error,
)

logger = logging.getLogger(__name__)
_runtimes: dict[tuple[asyncio.AbstractEventLoop, str], ProviderRuntime] = {}


class ProviderRuntime:
    def __init__(self, config: MemoryConfig, instance_id: str):
        self.config = config
        self.slots = asyncio.Semaphore(config.max_concurrency)
        self.task: asyncio.Task[MemoryAdapter] | None = None
        self.calls: set[asyncio.Task] = set()
        self.closed = False
        self.instance_id = instance_id

    async def initialize(
        self, factory: Callable[[], Coroutine[Any, Any, MemoryAdapter]]
    ) -> MemoryAdapter:
        if self.closed:
            raise MemoryProviderUnavailableError("closed")
        if (
            self.task is None
            or self.task.cancelled()
            or (self.task.done() and self.task.exception() is not None)
        ):
            self.task = asyncio.create_task(factory())
            self.task.add_done_callback(_consume_exception)
        try:
            return await asyncio.wait_for(
                asyncio.shield(self.task), self.config.provider_init_timeout_seconds
            )
        except Exception as error:
            raise classify_error(error, mutation=False) from None

    async def call[Result](
        self,
        factory: Callable[[], Coroutine[Any, Any, MemoryAdapter]],
        operation: Literal["add", "search", "get", "get_all", "delete"],
        invoke: Callable[[MemoryAdapter], Awaitable[Result]],
    ) -> Result:
        adapter = await self.initialize(factory)
        mutation = operation in {"add", "delete"}
        dispatched = False
        try:
            async with asyncio.timeout(self.config.provider_timeout_seconds):
                await self.slots.acquire()

                async def execute():
                    try:
                        return await invoke(adapter)
                    finally:
                        self.slots.release()

                dispatched = True
                task = asyncio.create_task(execute())
                self.calls.add(task)
                task.add_done_callback(self.calls.discard)
                task.add_done_callback(_consume_exception)
                # Cancellation cannot stop a synchronous SDK thread or undo a
                # remote mutation. Keep its capacity reserved until it finishes.
                return await asyncio.shield(task)
        except Exception as error:
            safe = classify_error(error, mutation=mutation and dispatched)
            raise safe from None

    async def close(self):
        self.closed = True
        if self.task is None:
            return
        task = self.task

        async def close_initialized():
            try:
                adapter = await asyncio.shield(task)
                if self.calls:
                    await asyncio.gather(*self.calls, return_exceptions=True)
                await adapter.aclose()
            except Exception:
                logger.warning("Memory provider shutdown failed")

        cleanup = asyncio.create_task(close_initialized())
        try:
            await asyncio.wait_for(asyncio.shield(cleanup), self.config.provider_timeout_seconds)
        except TimeoutError:
            # A synchronous OSS initializer cannot be killed by asyncio. Keep
            # ownership so its resources are closed when the thread returns.
            logger.warning("Memory provider shutdown awaiting outstanding SDK work")


def _consume_exception(task: asyncio.Task) -> None:
    # A caller may have already timed out. Consume late SDK failures so asyncio
    # never prints their private exception bodies as unhandled task failures.
    if not task.cancelled():
        task.exception()


def runtime_for(config: MemoryConfig) -> ProviderRuntime:
    identity = asdict(config)
    if config.mem0_configured and config.mem0_mode == "oss":
        identity["resolved_oss"] = oss_mem0_config(config)
    instance_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    key = (asyncio.get_running_loop(), instance_id)
    if key not in _runtimes:
        _runtimes[key] = ProviderRuntime(config, instance_id)
    return _runtimes[key]


async def close_memory_providers() -> None:
    loop = asyncio.get_running_loop()
    for key in [key for key in _runtimes if key[0] is loop]:
        await _runtimes.pop(key).close()
