from datetime import date

import backend.core.cache as core_cache
from backend.core.cache import cache_key


def calendar_items_cache_key(user_id: str, start_date: date, end_date: date) -> str:
    return cache_key(
        "calendar",
        "items",
        user_id,
        start_date.isoformat(),
        end_date.isoformat(),
    )


async def invalidate_calendar_cache(user_id: str) -> None:
    await core_cache.cache_delete_pattern(cache_key("calendar", "items", user_id, "*"))
