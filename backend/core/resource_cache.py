from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from backend.core.cache import cache_get_json, cache_set_json


async def get_cached_model_list[ModelT: BaseModel](
    key: str,
    model: type[ModelT],
) -> tuple[list[ModelT], int] | None:
    payload = await cache_get_json(key)
    if payload is None:
        return None
    items = [model.model_validate(item) for item in payload.get("items", [])]
    return items, int(payload.get("total", 0))


async def set_cached_model_list[ModelT: BaseModel](
    key: str,
    items: Sequence[ModelT],
    *,
    total: int,
    ttl_seconds: int,
) -> None:
    await cache_set_json(
        key,
        {
            "items": [item.model_dump(mode="json") for item in items],
            "total": total,
        },
        ttl_seconds=ttl_seconds,
    )


async def get_cached_model_items[ModelT: BaseModel](
    key: str,
    model: type[ModelT],
) -> list[ModelT] | None:
    payload = await cache_get_json(key)
    if payload is None:
        return None
    return [model.model_validate(item) for item in payload.get("items", [])]


async def set_cached_model_items[ModelT: BaseModel](
    key: str,
    items: Sequence[ModelT],
    *,
    ttl_seconds: int,
) -> None:
    await cache_set_json(
        key,
        {"items": [item.model_dump(mode="json") for item in items]},
        ttl_seconds=ttl_seconds,
    )
