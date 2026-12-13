from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.identity import auth as identity_service
from backend.modules.identity import router
from backend.modules.identity.auth import IdentityService
from backend.modules.identity.schemas import ProfileUpdate, UserProfileUpdate
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_update_me_omitted_name_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    user = SimpleNamespace(
        id="user-1",
        email="user@example.test",
        full_name="Existing Name",
        is_verified=True,
        mfa_enabled=False,
    )
    update_profile = AsyncMock()

    class Service:
        def __init__(self, _db: object) -> None:
            self.update_profile = update_profile

    monkeypatch.setattr(router, "UsersService", Service)

    response = await router.update_me(UserProfileUpdate(), object(), user)

    update_profile.assert_not_awaited()
    assert response.full_name == "Existing Name"


@pytest.mark.asyncio
async def test_update_me_explicit_null_clears_name(monkeypatch: pytest.MonkeyPatch) -> None:
    user = SimpleNamespace(
        id="user-1",
        email="user@example.test",
        full_name=None,
        is_verified=True,
        mfa_enabled=False,
    )
    update_profile = AsyncMock(return_value=user)

    class Service:
        def __init__(self, _db: object) -> None:
            self.update_profile = update_profile

    monkeypatch.setattr(router, "UsersService", Service)

    response = await router.update_me(UserProfileUpdate(full_name=None), object(), user)

    update_profile.assert_awaited_once_with(user, None)
    assert response.full_name is None


@pytest.mark.asyncio
async def test_refresh_rejects_token_at_expiry_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2030, 1, 1, tzinfo=UTC)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, _tz: object = None) -> datetime:
            return now

    monkeypatch.setattr(identity_service, "datetime", FrozenDateTime)
    session = SimpleNamespace(is_revoked=False, expires_at=now)
    service = IdentityService.__new__(IdentityService)
    service.repo = SimpleNamespace(get_refresh_session_by_hash=AsyncMock(return_value=session))

    with pytest.raises(HTTPException) as error:
        await service.refresh("expired-token")

    assert error.value.status_code == 401


@pytest.mark.parametrize(
    ("field", "limit"),
    [("bio", 1000), ("location", 255), ("website", 500)],
)
def test_profile_update_enforces_frontend_field_limits(field: str, limit: int) -> None:
    with pytest.raises(ValueError):
        ProfileUpdate(**{field: "x" * (limit + 1)})
