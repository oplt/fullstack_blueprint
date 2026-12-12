from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.notifications.repository import NotificationsRepository
from backend.modules.notifications.service import NotificationsService
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_dedupe_key_is_scoped_to_user_and_channel() -> None:
    db = AsyncMock(spec=AsyncSession)
    service = NotificationsService(db)
    service.repository.get_or_create_preferences = AsyncMock(
        return_value=SimpleNamespace(
            email_enabled=True, push_enabled=True, marketing_enabled=True, locale="en"
        )
    )
    service.repository.create_deduped = AsyncMock(
        side_effect=lambda user_id, *_args, **_kwargs: (SimpleNamespace(id=user_id), True)
    )
    service.repository.create_delivery = AsyncMock()

    for user in ("alice", "bob"):
        await service.publish(user, notification_type="system", title="Hello", dedupe_key="shared")

    keys = [call.kwargs["dedupe_key"] for call in service.repository.create_deduped.await_args_list]
    assert keys[0] != keys[1]
    assert len(keys[0]) == len(keys[1]) == 64


@pytest.mark.asyncio
async def test_deduped_insert_is_atomic() -> None:
    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: "new-id")
    db.get.return_value = SimpleNamespace(id="new-id")
    repository = NotificationsRepository(db)

    row, created = await repository.create_deduped(
        "alice",
        "system",
        "Hello",
        None,
        channel="in_app",
        template_key=None,
        locale="en",
        dedupe_key="key",
    )

    assert created is True
    assert row.id == "new-id"
    assert "ON CONFLICT (dedupe_key) DO NOTHING" in str(db.execute.await_args.args[0])


@pytest.mark.asyncio
async def test_notification_counts_include_all_pages() -> None:
    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = SimpleNamespace(one=lambda: (51, 3))

    assert await NotificationsRepository(db).counts_for_user("alice") == (51, 3)
    assert "notifications.user_id" in str(db.execute.await_args.args[0])
