import asyncio
from uuid import uuid4

import pytest
import pytest_asyncio
import redis.asyncio as redis

from backend.core.cache import redis_client_override
from backend.core.config import settings
from backend.core.rate_limit import (
    acquire_concurrency_lease,
    release_concurrency_lease,
    reserve_audio_quota,
)

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def redis_client():
    client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis is not available for integration tests")
    token = redis_client_override.set(client)
    try:
        yield client
    finally:
        redis_client_override.reset(token)
        await client.aclose()


def _key() -> str:
    return f"test:stt:lease:{uuid4().hex}"


@pytest.mark.asyncio
async def test_lease_limit_and_release(redis_client):
    key = _key()
    try:
        first = await acquire_concurrency_lease(key, 2, 30)
        second = await acquire_concurrency_lease(key, 2, 30)
        assert first is not None and second is not None
        assert await acquire_concurrency_lease(key, 2, 30) is None

        await release_concurrency_lease(key, first)
        assert await acquire_concurrency_lease(key, 2, 30) is not None
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_duplicate_release_is_safe(redis_client):
    key = _key()
    try:
        lease = await acquire_concurrency_lease(key, 1, 30)
        assert lease is not None
        await release_concurrency_lease(key, lease)
        await release_concurrency_lease(key, lease)
        assert await acquire_concurrency_lease(key, 1, 30) is not None
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_expired_lease_is_reclaimed(redis_client):
    key = _key()
    try:
        crashed = await acquire_concurrency_lease(key, 1, 1)
        assert crashed is not None
        await asyncio.sleep(1.2)
        assert await acquire_concurrency_lease(key, 1, 5) is not None
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_concurrent_acquisition_respects_limit(redis_client):
    key = _key()
    try:
        leases = await asyncio.gather(*(acquire_concurrency_lease(key, 3, 30) for _ in range(12)))
        granted = [lease for lease in leases if lease is not None]
        assert len(granted) == 3
        for lease in granted:
            await release_concurrency_lease(key, lease)
    finally:
        await redis_client.delete(key)


@pytest.mark.asyncio
async def test_audio_quota_reserves_both_counters_atomically(redis_client):
    user_key = _key()
    org_key = _key()
    try:
        assert await reserve_audio_quota(
            user_key=user_key,
            org_key=org_key,
            user_limit=20,
            org_limit=10,
            amount=6,
            window_seconds=60,
        )
        assert (
            await reserve_audio_quota(
                user_key=user_key,
                org_key=org_key,
                user_limit=20,
                org_limit=10,
                amount=6,
                window_seconds=60,
            )
            is False
        )
        assert await redis_client.get(user_key) == "6"
        assert await redis_client.get(org_key) == "6"
    finally:
        await redis_client.delete(user_key, org_key)
