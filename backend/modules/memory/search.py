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
    # Admission to the shared I/O budget is separate from provider execution
    # time. Otherwise a queued read consumes the timeout before its provider call
    # starts, causing false failures under semaphore saturation.
    async with _read_limit(asyncio.get_running_loop(), config.max_concurrency):
        async with asyncio.timeout(SEARCH_TIMEOUT_SECONDS):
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

    # Mem0 cannot express an absent run ID as an exact filter. A broad episodic
    # query could fill top-k with records from other event scopes before local
    # authorization. The owner-scoped SQL index remains available for recall.
    scoped_levels = [
        level for level in levels if level != MemoryLevel.EPISODIC or request.run_id is not None
    ]
    return await asyncio.gather(*[search(level) for level in scoped_levels], return_exceptions=True)


def _merge_channel(
    items: dict[str, MemoryItem], record: MemoryItem, channel: str, rank: int
) -> None:
    if record.id not in items:
        items[record.id] = replace(record, channel_ranks={})
    item = items[record.id]
    item.channel_ranks[channel] = min(rank, item.channel_ranks.get(channel, rank))


async def _hydrate_lexical(
    provider: Mem0Client,
    config: MemoryConfig,
    ids: list[str],
) -> dict[str, MemoryItem | BaseException]:
    """Hydrate authorized lexical IDs in bounded batches with one fair deadline."""
    hydrated: dict[str, MemoryItem | BaseException] = {}
    if not ids:
        return hydrated
    batch_size = max(1, config.max_concurrency)
    try:
        async with asyncio.timeout(SEARCH_TIMEOUT_SECONDS):
            for offset in range(0, len(ids), batch_size):
                batch = ids[offset : offset + batch_size]
                results = await asyncio.gather(
                    *[provider_read(lambda key=key: provider.get(key), config) for key in batch],
                    return_exceptions=True,
                )
                hydrated.update(
                    {
                        key: result
                        for key, result in zip(batch, results, strict=False)
                        if result is not None
                    }
                )
    except TimeoutError:
        pass
    return hydrated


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
    lexical_by_level: dict[MemoryLevel, list[str]] = {}
    if config.hybrid_search_enabled:
        for level in levels:
            # Scope/state/expiry filtering happens in SQL before each channel limit.
            lexical_by_level[level] = list(
                dict.fromkeys(
                    await index.find(
                        user_id=request.user_id,
                        level=level.value,
                        memory_type=None,
                        agent_id=request.agent_id,
                        run_id=request.run_id,
                        project_id=request.project_id
                        if level in {MemoryLevel.PROJECT, MemoryLevel.EPISODIC, MemoryLevel.SESSION}
                        else None,
                        content=request.query,
                        identity=None,
                        limit=limit,
                        as_of=datetime.now(UTC),
                        consent_required=config.consent_required,
                        provider_instance_id=getattr(provider, "instance_id", None),
                    )
                )
            )
    lexical_ids = list(
        dict.fromkeys(item_id for level_ids in lexical_by_level.values() for item_id in level_ids)
    )
    vector_task = vector_channels(provider, config, request, levels, limit)
    vectors, hydrated_by_id = await asyncio.gather(
        vector_task,
        _hydrate_lexical(provider, config, lexical_ids),
    )
    partial = (
        any(level == MemoryLevel.EPISODIC and not request.run_id for level in levels)
        or any(isinstance(value, BaseException) for value in [*vectors, *hydrated_by_id.values()])
        or len(hydrated_by_id) < len(lexical_ids)
    )
    if (
        vectors
        and all(isinstance(value, BaseException) for value in vectors)
        and not any(isinstance(record, MemoryItem) for record in hydrated_by_id.values())
    ):
        raise RuntimeError("Memory search unavailable")
    combined: dict[str, MemoryItem] = {}
    scoped_levels = [
        level for level in levels if level != MemoryLevel.EPISODIC or request.run_id is not None
    ]
    for level, result in zip(scoped_levels, vectors, strict=False):
        if isinstance(result, list):
            for rank, record in enumerate(result[:limit], 1):
                # Retain zero/unknown candidates for lexical rechecking, without
                # awarding semantic rank credit merely for having an ID.
                combined.setdefault(record.id, replace(record, channel_ranks={}))
                if has_semantic_signal(record):
                    _merge_channel(combined, record, f"semantic:{level.value}", rank)
    for level, level_ids in lexical_by_level.items():
        rank = 0
        for item_id in level_ids:
            record = hydrated_by_id.get(item_id)
            if isinstance(record, MemoryItem):
                rank += 1
                _merge_channel(
                    combined, replace(record, score=None), f"lexical:{level.value}", rank
                )
            elif record is None:
                partial = True
    return SearchChannels(list(combined.values()), partial)


def _merge_semantic_results(
    combined: dict[str, MemoryItem], semantic: list[MemoryItem], level: MemoryLevel
) -> None:
    for rank, record in enumerate(semantic, 1):
        combined.setdefault(record.id, replace(record, channel_ranks={}))
        if has_semantic_signal(record):
            _merge_channel(combined, record, f"semantic:{level.value}", rank)


async def _native_channels(  # noqa: C901 - native channel isolation
    provider: NativeMemoryProvider,
    config: MemoryConfig,
    request: MemorySearchRequest,
    levels: list[MemoryLevel],
    limit: int,
) -> SearchChannels:
    """Use one request session serially; each SQL channel scopes before LIMIT."""
    if not levels:
        return SearchChannels([], False)
    await provider.ensure_compatible()
    combined: dict[str, MemoryItem] = {}
    partial = False
    successful = False
    query_vector: list[float] | None = None
    semantic_ready = True
    try:
        async with asyncio.timeout(config.provider_timeout_seconds):
            query_vector = await provider.prepare_query_embedding(request.query)
    except Exception:
        semantic_ready = False
        partial = True
    for level in levels:
        filters = build_entity_filters(
            memory_level=level,
            user_id=request.user_id,
            agent_id=request.agent_id,
            run_id=request.run_id,
            project_id=request.project_id,
            app_id=config.app_id,
        )
        if semantic_ready and query_vector is not None:
            try:
                async with asyncio.timeout(config.provider_timeout_seconds):
                    async with provider.db.begin_nested():
                        semantic, stale = await provider.search_scoped_detailed(
                            query=request.query,
                            filters=filters,
                            top_k=limit,
                            query_vector=query_vector,
                        )
                successful = True
                # A stale row means some active rows lack current embeddings and
                # were excluded from semantic recall. Fresh rows are still
                # returned; only mark partial when this level yielded no
                # semantic results at all, so one stale row does not drop the
                # entire channel.
                if stale and not semantic:
                    partial = True
                _merge_semantic_results(combined, semantic, level)
            except Exception:
                partial = True
        if config.hybrid_search_enabled:
            try:
                async with asyncio.timeout(config.provider_timeout_seconds):
                    async with provider.db.begin_nested():
                        lexical = await provider.lexical_search(
                            query=request.query, filters=filters, top_k=limit
                        )
                successful = True
                for rank, record in enumerate(lexical, 1):
                    _merge_channel(
                        combined, replace(record, score=None), f"lexical:{level.value}", rank
                    )
            except Exception:
                partial = True
    if levels and not successful:
        raise RuntimeError("Native memory search unavailable")
    return SearchChannels(list(combined.values()), partial)
