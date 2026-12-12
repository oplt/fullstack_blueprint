import backend.core.cache as core_cache
from backend.core.cache import cache_key


def user_profile_cache_key(user_id: str) -> str:
    return cache_key("user", "profile", user_id)


def user_directory_cache_key(limit: int, offset: int) -> str:
    return cache_key("users", "directory", str(limit), str(offset))


async def invalidate_user_profile_cache(user_id: str) -> None:
    await core_cache.cache_delete(user_profile_cache_key(user_id))


async def invalidate_user_directory_cache() -> None:
    await core_cache.cache_delete_pattern(cache_key("users", "directory", "*"))
