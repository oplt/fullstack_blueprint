"""Independent scoped search channels; database access stays serial."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import lru_cache

from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemorySearchRequest
from backend.modules.memory.provider import Mem0Client, build_entity_filters
from backend.modules.memory.ranking import has_semantic_signal
from backend.modules.memory.vector_store import NativeMemoryProvider

MAX_CHANNEL_CANDIDATES = 50
SEARCH_TIMEOUT_SECONDS = 5.0


@lru_cache(maxsize=16)
def _read_limit(loop: asyncio.AbstractEventLoop, limit: int) -> asyncio.Semaphore:  # noqa: ARG001
    """Share the search I/O budget across requests on the same worker loop."""
    return asyncio.Semaphore(max(1, limit))


async def provider_read[Result](
    call: Callable[[], Awaitable[Result]],
    config: MemoryConfig,
) -> Result:
    async with asyncio.timeout(SEARCH_TIMEOUT_SECONDS):
        async with _read_limit(asyncio.get_running_loop(), config.max_concurrency):
            return await call()


@dataclass(slots=True)
class SearchChannels:
    items: list[MemoryItem]
    partial: bool


def eligible_levels(request: MemorySearchRequest, levels: list[MemoryLevel]) -> list[MemoryLevel]:
    return list(
        dict.fromkeys(
            level
            for level in levels
            if not (level == MemoryLevel.PROJECT and not request.project_id)
            and not (level == MemoryLevel.SESSION and not request.run_id)
        )
    )


async def vector_channels(
    provider: Mem0Client,
    config: MemoryConfig,
    request: MemorySearchRequest,
    levels: list[MemoryLevel],
    candidate_limit: int,
) -> list[list[MemoryItem] | BaseException]:
    async def search(level: MemoryLevel) -> list[MemoryItem]:
        return await provider_read(
            lambda: provider.search(
                query=request.query,
                memory_level=level,
                user_id=request.user_id,
                agent_id=request.agent_id,
                run_id=request.run_id,
                project_id=request.project_id,
                top_k=candidate_limit,
            ),
            config,
        )

    return await asyncio.gather(*[search(level) for level in levels], return_exceptions=True)


def _merge_channel(
    items: dict[str, MemoryItem], record: MemoryItem, channel: str, rank: int
) -> None:
    if record.id not in items:
        items[record.id] = replace(record, channel_ranks={})
    item = items[record.id]
    item.channel_ranks[channel] = min(rank, item.channel_ranks.get(channel, rank))


async def retrieve_channels(  # noqa: C901 - native and remote channels have distinct session rules
    provider: Mem0Client | NativeMemoryProvider,
    index: MemoryCandidateIndex,
    config: MemoryConfig,
    request: MemorySearchRequest,
    levels: list[MemoryLevel],
) -> SearchChannels:
    levels = eligible_levels(request, levels)
    limit = min(MAX_CHANNEL_CANDIDATES, max(30, (request.limit or config.default_limit) * 3))
    if isinstance(provider, NativeMemoryProvider):
        return await _native_channels(provider, config, request, levels, limit)
    lexical_ids: list[str] = []
    for level in levels if config.hybrid_search_enabled else []:
        # Scope/state/expiry filtering happens in SQL before each channel limit.
        lexical_ids.extend(
            await index.find(
                user_id=request.user_id,
                level=level.value,
                memory_type=None,
                agent_id=request.agent_id,
                run_id=request.run_id,
                project_id=request.project_id
                if level in {MemoryLevel.PROJECT, MemoryLevel.EPISODIC}
                else None,
                content=request.query,
                identity=None,
                limit=limit,
                as_of=datetime.now(UTC),
            )
        )
    lexical_ids = list(dict.fromkeys(lexical_ids))
    vector_task = vector_channels(provider, config, request, levels, limit)
    hydrated_task = asyncio.gather(
        *[provider_read(lambda key=key: provider.get(key), config) for key in lexical_ids],
        return_exceptions=True,
    )
    vectors, hydrated = await asyncio.gather(vector_task, hydrated_task)
    partial = any(isinstance(value, BaseException) for value in [*vectors, *hydrated])
    if (
        vectors
        and all(isinstance(value, BaseException) for value in vectors)
        and not any(isinstance(record, MemoryItem) for record in hydrated)
    ):
        raise RuntimeError("Memory search unavailable")
    combined: dict[str, MemoryItem] = {}
    for result in vectors:
        if isinstance(result, list):
            for rank, record in enumerate(result[:limit], 1):
                # Retain zero/unknown candidates for lexical rechecking, without
                # awarding semantic rank credit merely for having an ID.
                combined.setdefault(record.id, replace(record, channel_ranks={}))
                if has_semantic_signal(record):
                    _merge_channel(combined, record, "semantic", rank)
    for rank, record in enumerate(hydrated, 1):
        if isinstance(record, MemoryItem):
            _merge_channel(combined, replace(record, score=None), "lexical", rank)
        elif record is None:
            partial = True
    return SearchChannels(list(combined.values()), partial)


async def _native_channels(
    provider: NativeMemoryProvider,
    config: MemoryConfig,
    request: MemorySearchRequest,
    levels: list[MemoryLevel],
    limit: int,
) -> SearchChannels:
    """Use one request session serially; each SQL channel scopes before LIMIT."""
    combined: dict[str, MemoryItem] = {}
    partial = False
    successful = False
    for level in levels:
        filters = build_entity_filters(
            memory_level=level,
            user_id=request.user_id,
            agent_id=request.agent_id,
            run_id=request.run_id,
            project_id=request.project_id,
            app_id=config.app_id,
        )
        try:
            semantic = await provider.search_scoped(
                query=request.query, filters=filters, top_k=limit
            )
            successful = True
            for rank, record in enumerate(semantic, 1):
                combined.setdefault(record.id, replace(record, channel_ranks={}))
                if has_semantic_signal(record):
                    _merge_channel(combined, record, "semantic", rank)
        except Exception:
            partial = True
        if config.hybrid_search_enabled:
            try:
                lexical = await provider.lexical_search(
                    query=request.query, filters=filters, top_k=limit
                )
                successful = True
                for rank, record in enumerate(lexical, 1):
                    _merge_channel(combined, replace(record, score=None), "lexical", rank)
            except Exception:
                partial = True
    if levels and not successful:
        raise RuntimeError("Native memory search unavailable")
    return SearchChannels(list(combined.values()), partial)
