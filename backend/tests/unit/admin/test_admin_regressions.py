from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.admin.settings import service as settings_module
from backend.modules.admin.settings.schemas import DatabaseSettingUpdate
from backend.modules.admin.settings.service import SettingsService
from backend.modules.identity import public as identity_public
from pydantic import ValidationError


@pytest.mark.asyncio
async def test_database_setting_commit_and_cache_invalidation_follow_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())
    setting = SimpleNamespace(id="setting-1")
    service = SettingsService(db)
    service.repo = SimpleNamespace(
        get_by_key=AsyncMock(return_value=None), create=AsyncMock(return_value=setting)
    )
    invalidate = AsyncMock()
    monkeypatch.setattr(settings_module, "invalidate_settings_related_caches", invalidate)

    await service.create_database_setting("key", "value", None)

    db.commit.assert_not_awaited()
    invalidate.assert_not_awaited()
    await service.save()
    db.commit.assert_awaited_once()
    invalidate.assert_awaited_once()


def test_database_setting_patch_rejects_explicit_null_value() -> None:
    with pytest.raises(ValidationError):
        DatabaseSettingUpdate(value=None)
    assert DatabaseSettingUpdate().model_dump(exclude_unset=True) == {}


@pytest.mark.asyncio
async def test_deactivation_revokes_sessions_in_account_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = SimpleNamespace(
        id="user-1",
        email="user@example.test",
        full_name=None,
        is_active=True,
        is_verified=True,
        is_admin=False,
        mfa_enabled=False,
        created_at=datetime.now(UTC),
    )
    get_user = AsyncMock(return_value=user)
    revoke = AsyncMock()
    monkeypatch.setattr(identity_public.IdentityRepository, "get_user_by_id", get_user)
    monkeypatch.setattr(
        identity_public.IdentityRepository, "revoke_all_refresh_sessions_for_user", revoke
    )

    result = await identity_public.set_account_active(object(), user.id, is_active=False)

    assert result is not None and not result.is_active
    revoke.assert_awaited_once_with(user.id)
