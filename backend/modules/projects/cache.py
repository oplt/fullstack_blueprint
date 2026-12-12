import backend.core.cache as core_cache
from backend.core.cache import cache_key


def project_list_cache_key(user_id: str, limit: int, offset: int) -> str:
    return cache_key("projects", "list", user_id, str(limit), str(offset))


async def invalidate_project_list_cache(user_id: str) -> None:
    await core_cache.cache_delete_pattern(cache_key("projects", "list", user_id, "*"))
