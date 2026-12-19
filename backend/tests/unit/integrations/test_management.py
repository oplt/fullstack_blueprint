from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.integrations.api_key_routes import rotate_api_key
from backend.modules.integrations.api_keys import ApiKeyService
from backend.modules.integrations.models import ApiKey, WebhookEndpoint
from backend.modules.integrations.repository import IntegrationRepository
from backend.modules.integrations.schemas import ApiKeyRotateRequest
from backend.modules.integrations.webhooks import WebhookService
from sqlalchemy.dialects import postgresql


@pytest.mark.asyncio
async def test_key_rotation_lookup_locks_only_the_owners_key() -> None:
    db = AsyncMock()
    await IntegrationRepository(db).get_api_key_for_user("user", "old", lock=True)

    sql = str(db.scalar.await_args.args[0].compile(dialect=postgresql.dialect()))
    assert "api_keys.user_id =" in sql
    assert "api_keys.id =" in sql
    assert "FOR UPDATE" in sql


@pytest.mark.asyncio
async def test_key_rotation_commits_once_after_both_audit_events(monkeypatch) -> None:
    db = AsyncMock()
    service = ApiKeyService(db)
    previous = ApiKey(
        id="old",
        user_id="user",
        name="automation",
        scopes_json=["read"],
        expires_at=None,
        tenant_id=None,
        rate_limit_per_minute=17,
    )
    replacement = ApiKey(id="new", scopes_json=["read"])
    service.repo.get_api_key_for_user = AsyncMock(return_value=previous)
    service.repo.create_api_key = AsyncMock(return_value=replacement)
    actions = []

    class Audit:
        def __init__(self, _db):
            pass

        async def log(self, action, **_kwargs):
            actions.append(action)
            db.commit.assert_not_awaited()

    monkeypatch.setattr("backend.modules.integrations.api_keys.AuditRepository", Audit)
    result, plaintext = await service.rotate_api_key_for_user(SimpleNamespace(id="user"), "old")

    assert result is replacement
    assert plaintext.startswith("gap_")
    assert previous.revoked_at is not None
    assert actions == ["api_key.created", "api_key.rotated"]
    assert service.repo.get_api_key_for_user.await_args.kwargs == {"lock": True}
    assert service.repo.create_api_key.await_args.kwargs["rate_limit_per_minute"] == 17
    db.commit.assert_awaited_once()
    db.refresh.assert_not_awaited()


@pytest.mark.asyncio
async def test_key_rotation_does_not_commit_when_audit_fails(monkeypatch) -> None:
    db = AsyncMock()
    service = ApiKeyService(db)
    service.repo.get_api_key_for_user = AsyncMock(
        return_value=ApiKey(id="old", name="automation", scopes_json=[], rate_limit_per_minute=60)
    )
    service.repo.create_api_key = AsyncMock(return_value=ApiKey(id="new", scopes_json=[]))

    class Audit:
        def __init__(self, _db):
            pass

        async def log(self, action, **_kwargs):
            if action == "api_key.rotated":
                raise RuntimeError("audit unavailable")

    monkeypatch.setattr("backend.modules.integrations.api_keys.AuditRepository", Audit)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        await service.rotate_api_key_for_user(SimpleNamespace(id="user"), "old")
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_rotation_route_preserves_existing_rate_when_request_omits_it(monkeypatch) -> None:
    replacement = ApiKey(
        id="new",
        name="automation",
        key_prefix="gap_prefix",
        scopes_json=[],
        created_at=datetime.now(UTC),
        rate_limit_per_minute=17,
    )
    service = SimpleNamespace(
        rotate_api_key_for_user=AsyncMock(return_value=(replacement, "gap_secret"))
    )
    monkeypatch.setattr(
        "backend.modules.integrations.api_key_routes.ApiKeyService", lambda _db: service
    )

    await rotate_api_key(
        "old", ApiKeyRotateRequest.model_validate({}), AsyncMock(), SimpleNamespace(id="user")
    )

    assert service.rotate_api_key_for_user.await_args.kwargs["rate_limit_per_minute"] is None


@pytest.mark.asyncio
async def test_webhook_patch_can_clear_description_without_nulling_events() -> None:
    db = AsyncMock()
    service = WebhookService(db)
    webhook = WebhookEndpoint(
        id="hook",
        user_id="user",
        target_url="https://example.test/hook",
        description="Old description",
        events_json=["platform.test"],
        is_active=True,
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    service.repo.get_webhook_for_user = AsyncMock(return_value=webhook)

    result = await service.update_webhook_for_user(
        SimpleNamespace(id="user"), "hook", {"description": None, "events": None}
    )

    assert result.description is None
    assert result.events_json == ["platform.test"]
    db.commit.assert_awaited_once()
