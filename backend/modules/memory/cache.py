from __future__ import annotations

import math

from pydantic import TypeAdapter, ValidationError

from backend.core.cache import cache_delete_pattern, cache_key
from backend.modules.memory.domain import MemoryItem

_CACHE_ITEMS = TypeAdapter(list[MemoryItem])


def memory_search_cache_pattern(*, user_id: str) -> str:
    return cache_key("memory", "search", user_id, "*")


def serialize_memory_items(items: list[MemoryItem]) -> list[dict]:
    return [
        {
            "id": item.id,
            "content": item.content,
            "score": item.score,
            "score_kind": item.score_kind,
            "channel_ranks": item.channel_ranks,
            "fusion_score": item.fusion_score,
            "relevance_score": item.relevance_score,
            "ranking_score": item.ranking_score,
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            "metadata": item.metadata.to_dict(),
        }
        for item in items
    ]


def deserialize_memory_items(payload: list[dict] | None) -> list[MemoryItem] | None:
    if payload is None:
        return None

    try:
        items = _CACHE_ITEMS.validate_python(payload)
    except ValidationError:
        return None
    for item in items:
        scores = (item.score, item.fusion_score, item.relevance_score, item.ranking_score)
        if any(value is not None and not math.isfinite(value) for value in scores):
            return None
        if any(rank < 1 for rank in item.channel_ranks.values()):
            return None
    return items


async def invalidate_memory_search_cache(*, user_id: str) -> None:
    await cache_delete_pattern(memory_search_cache_pattern(user_id=user_id))
