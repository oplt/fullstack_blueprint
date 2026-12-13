"""MCP-B02: multiple accounts and explicit organization-owned integrations.

Owner scope invariants under test:
- personal connections keep owner_id set and organization_id NULL (and vice versa)
- multiple accounts per owner scope and server are only possible behind the
  explicit multiple-account gate, capped per server
- organization connections require verified membership; management operations
  require owner/admin, member access is read-only
- revoking membership blocks execution before dispatch
- credentials, consent and revocation of one account never affect another
"""

from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.identity.models import User
from backend.modules.identity.organizations.models import Organization, OrganizationMember
from backend.modules.integrations.models import TenantIntegration
from backend.modules.mcp import service as module
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.registry import MAX_ACCOUNTS_PER_SERVER, tool_id
from backend.modules.mcp.schemas import ConnectRequest
from backend.modules.mcp.service import McpOwnerScope, McpService, resolve_owner_scope
from backend.tests.factories.integrations import seed_mcp
from backend.tests.fakes.mcp_server import CATALOG, SERVER
from fastapi import HTTPException
from sqlalchemy import delete, func, insert, select

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.usefixtures("enable_mcp"),
]

ORG = "org-1"
OWNER = "owner"
ADMIN = "org-admin"
MEMBER = "org-member"
OUTSIDER = "outsider"


async def seed_accounts(db) -> None:
    """Users, an organization with owner/admin/member, an outsider, and one
    pre-seeded personal connection definition row."""
    await seed_mcp(db)
    for user_id in (ADMIN, MEMBER, OUTSIDER):
        await db.execute(
            insert(User).values(id=user_id, email=f"{user_id}@example.test", password_hash="x")  # noqa: S106
        )
    await db.execute(insert(Organization).values(id=ORG, owner_id=OWNER, name="Org", slug="org-1"))
    await db.execute(
        insert(OrganizationMember).values(organization_id=ORG, user_id=OWNER, role="owner")
    )
    await db.execute(
        insert(OrganizationMember).values(organization_id=ORG, user_id=ADMIN, role="admin")
    )
    await db.execute(
        insert(OrganizationMember).values(organization_id=ORG, user_id=MEMBER, role="member")
    )
    await db.commit()


def gates(monkeypatch, *, multiple: bool = True, org: bool = True) -> None:
    monkeypatch.setattr(settings, "AI_MCP_MULTIPLE_ACCOUNTS", multiple)
    monkeypatch.setattr(settings, "AI_MCP_ORGANIZATION_INTEGRATIONS", org)


def mock_discover(monkeypatch) -> None:
    monkeypatch.setattr(module, "servers", lambda: {"test": SERVER})

    async def discover(*_args, **_kwargs):
        return CATALOG

    monkeypatch.setattr(module.client, "discover", discover)


async def connect(db, owner, *, label=None):
    payload = ConnectRequest(server_name="test", bearer_token="token", label=label)  # noqa: S106
    return await McpService(db).connect(owner, payload)


async def fresh_connections(db) -> None:
    """Remove seeded connections so tests create accounts from scratch."""
    await db.execute(delete(McpConnection))
    await db.execute(delete(TenantIntegration))
    await db.commit()
    # Simulate the transaction opened by the route's capability dependency.
    await db.get(TenantIntegration, "integration")


async def approve(db, connection_id: str) -> str:
    row = await db.get(McpConnection, connection_id)
    identifier = tool_id(connection_id, CATALOG[0])
    row.approved = [identifier]
    await db.commit()
    return identifier


async def test_single_account_per_server_is_default(migrated_db, monkeypatch):
    """Without the multiple-account gate the personal MVP behavior is preserved."""
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch, multiple=False)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    await connect(db, OWNER)
    with pytest.raises(HTTPException, match="Disconnect the existing connection"):
        await connect(db, OWNER)
    assert await db.scalar(select(func.count()).select_from(McpConnection)) == 1


async def test_two_accounts_same_server_same_user(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    first = await connect(db, OWNER, label="Work")
    second = await connect(db, OWNER, label="Personal")
    assert first.id != second.id
    views = await McpService(db).list_connections(McpOwnerScope.personal(OWNER))
    assert {view.id for view in views} == {first.id, second.id}
    assert all(view.label in {"Work", "Personal"} for view in views)
    integrations = await db.scalars(
        select(TenantIntegration).where(TenantIntegration.tenant_id == OWNER)
    )
    assert len(integrations.all()) == 2
    assert len({row.provider_account_id for row in await db.scalars(select(McpConnection))}) == 2


async def test_account_cap_per_scope_and_server(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    for _ in range(MAX_ACCOUNTS_PER_SERVER):
        await connect(db, OWNER)
    with pytest.raises(HTTPException, match="account"):
        await connect(db, OWNER)


async def test_duplicate_label_is_not_an_identity(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    first = await connect(db, OWNER, label="Work")
    second = await connect(db, OWNER, label="Work")
    assert first.id != second.id
    assert first.label == second.label == "Work"


async def test_rotation_and_revocation_hit_only_selected_account(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    first = await connect(db, OWNER, label="Work")
    second = await connect(db, OWNER, label="Personal")
    await McpService(db).rotate_credentials(
        McpOwnerScope.personal(OWNER),
        second.id,
        module.CredentialUpdateRequest(bearer_token="other-token"),  # noqa: S106
    )
    rows = {row.id: row for row in await db.scalars(select(McpConnection))}
    assert rows[first.id].status == "connected"
    assert rows[second.id].status == "connected"
    integrations = {row.id: row for row in await db.scalars(select(TenantIntegration))}
    first_credentials = integrations[rows[first.id].integration_id].encrypted_credentials
    second_credentials = integrations[rows[second.id].integration_id].encrypted_credentials
    assert first_credentials != second_credentials
    await McpService(db).disconnect(McpOwnerScope.personal(OWNER), second.id)
    rows = {row.id: row for row in await db.scalars(select(McpConnection))}
    assert rows[first.id].status == "connected"
    assert rows[second.id].status == "revoked"


@pytest.mark.parametrize("actor", [OWNER, ADMIN, MEMBER, OUTSIDER])
@pytest.mark.parametrize("enabled", [False, True])
async def test_organization_lifecycle_is_explicitly_gated(migrated_db, monkeypatch, actor, enabled):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch, org=enabled)
    discover = AsyncMock()
    monkeypatch.setattr(module.client, "discover", discover)
    scope = McpOwnerScope.organization(ORG, actor_id=actor)
    svc = McpService(db)
    for operation in (
        lambda: connect(db, scope),
        lambda: svc.list_connections(scope),
        lambda: svc.preflight(scope, "connection"),
        lambda: svc.disconnect(scope, "connection"),
        lambda: svc.execute(scope, "connection", "tool", {}, "run"),
    ):
        with pytest.raises(HTTPException) as exc:
            await operation()
        assert exc.value.status_code == 403
    discover.assert_not_awaited()


async def test_owner_scope_resolver_checks_current_roles(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    for actor in (OUTSIDER, MEMBER):
        with pytest.raises(HTTPException) as exc:
            await resolve_owner_scope(db, actor, ORG, manage=True)
        assert exc.value.status_code == 403


async def test_cursor_pagination_covers_multiple_accounts(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    created = [await connect(db, OWNER) for _ in range(3)]
    page = await McpService(db).connection_page(
        McpOwnerScope.personal(OWNER), archived=False, cursor=None, limit=2
    )
    assert len(page.items) == 2
    assert page.next_cursor is not None
    second = await McpService(db).connection_page(
        McpOwnerScope.personal(OWNER), archived=False, cursor=page.next_cursor, limit=2
    )
    assert {item.id for item in page.items + second.items} == {row.id for row in created}


async def test_explicit_reconnect_preserves_only_selected_account(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    first = await connect(db, OWNER, label="Same")
    second = await connect(db, OWNER, label="Same")
    await McpService(db).disconnect(OWNER, first.id)
    await McpService(db).disconnect(OWNER, second.id)
    result = await McpService(db).connect(
        OWNER,
        ConnectRequest(
            server_name="test",
            bearer_token="replacement",  # noqa: S106
            reconnect_connection_id=first.id,
        ),
    )
    assert result.id == first.id
    other = await db.get(McpConnection, second.id)
    assert other.status == "revoked"
    monkeypatch.setattr(settings, "AI_MCP_MULTIPLE_ACCOUNTS", False)
    await McpService(db).disconnect(OWNER, first.id)
    with pytest.raises(HTTPException, match="explicit reconnect"):
        await connect(db, OWNER)


async def test_foreign_reconnect_denied_before_remote_io(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    discovery = AsyncMock()
    monkeypatch.setattr(module.client, "discover", discovery)
    with pytest.raises(HTTPException) as exc:
        await McpService(db).connect(
            OUTSIDER,
            ConnectRequest(
                server_name="test",
                bearer_token="replacement",  # noqa: S106
                reconnect_connection_id="connection",
            ),
        )
    assert exc.value.status_code == 404
    discovery.assert_not_awaited()


@pytest.mark.parametrize("organization", [ORG, "foreign-org"])
async def test_routes_never_fall_back_to_personal_scope(migrated_db, organization):
    from types import SimpleNamespace  # noqa: PLC0415

    import httpx  # noqa: PLC0415
    from backend.core.db.dependencies import get_db  # noqa: PLC0415
    from backend.modules.identity.dependencies import get_current_principal  # noqa: PLC0415
    from backend.modules.mcp import router  # noqa: PLC0415
    from fastapi import FastAPI  # noqa: PLC0415

    _, db = migrated_db
    await seed_accounts(db)
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(id=OWNER)
    svc = McpService(db)
    svc.list_connections = AsyncMock()
    app.dependency_overrides[router.service] = lambda: svc
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/connections", headers={"X-Organization-Id": organization})
    assert response.status_code == 403
    svc.list_connections.assert_not_awaited()


async def test_concurrent_accounts_cannot_exceed_cap(migrated_db, monkeypatch):
    import asyncio  # noqa: PLC0415

    from sqlalchemy.ext.asyncio import AsyncSession  # noqa: PLC0415

    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    for _ in range(MAX_ACCOUNTS_PER_SERVER - 1):
        await connect(db, OWNER)

    async def create():
        async with AsyncSession(db.bind) as session:
            return await connect(session, OWNER)

    outcomes = await asyncio.gather(create(), create(), return_exceptions=True)
    assert sum(isinstance(outcome, HTTPException) for outcome in outcomes) == 1
    error = next(outcome for outcome in outcomes if isinstance(outcome, HTTPException))
    assert error.status_code == 409
    assert (
        await McpService(db).repo.count_active_for_server(OWNER, "test") == MAX_ACCOUNTS_PER_SERVER
    )
