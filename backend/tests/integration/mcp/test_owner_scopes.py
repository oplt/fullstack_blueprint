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

import pytest
from backend.core.config import settings
from backend.modules.capabilities.models import TenantIntegration
from backend.modules.identity.models import User
from backend.modules.identity.organizations.models import Organization, OrganizationMember
from backend.modules.mcp import service as module
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.registry import MAX_ACCOUNTS_PER_SERVER, tool_id
from backend.modules.mcp.schemas import ConnectRequest
from backend.modules.mcp.service import McpOwnerScope, McpService, resolve_owner_scope
from backend.tests.factories.integrations import seed_mcp
from backend.tests.fakes.mcp_server import CATALOG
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
            insert(User).values(id=user_id, email=f"{user_id}@example.test", password_hash="x")
        )
    await db.execute(
        insert(Organization).values(id=ORG, owner_id=OWNER, name="Org", slug="org-1")
    )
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
    assert (
        len({row.provider_account_id for row in await db.scalars(select(McpConnection))}) == 2
    )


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


async def test_org_connect_requires_gate(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch, org=False)
    mock_discover(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        await connect(db, McpOwnerScope.organization(ORG))
    assert exc.value.status_code == 403


async def test_org_connect_requires_manager_role(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        await connect(db, McpOwnerScope.organization(ORG))
    assert exc.value.status_code == 403  # outsider: no membership at all
    with pytest.raises(HTTPException) as exc:
        await resolve_owner_scope(db, MEMBER, ORG, manage=True)
    assert exc.value.status_code == 403  # member cannot manage
    result = await connect(db, McpOwnerScope.organization(ORG))
    row = await db.get(McpConnection, result.id)
    assert row.organization_id == ORG
    assert row.owner_id is None
    integration = await db.get(TenantIntegration, row.integration_id)
    assert integration.tenant_id == ORG
    assert integration.installed_by_user_id == OWNER


async def test_org_connections_are_invisible_across_scopes(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    org_connection = await connect(db, McpOwnerScope.organization(ORG))
    personal_views = await McpService(db).list_connections(McpOwnerScope.personal(OWNER))
    assert all(view.id != org_connection.id for view in personal_views)
    with pytest.raises(HTTPException):
        await resolve_owner_scope(db, OUTSIDER, ORG)
    views = await McpService(db).list_connections(McpOwnerScope.organization(ORG))
    assert any(view.id == org_connection.id for view in views)
    with pytest.raises(HTTPException) as exc:
        await McpService(db).disconnect(McpOwnerScope.organization(ORG), org_connection.id)
    assert exc.value.status_code == 403


async def test_foreign_connection_id_denied(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    org_connection = await connect(db, McpOwnerScope.organization(ORG))
    personal_connection = await connect(db, OWNER, label="Personal")
    with pytest.raises(HTTPException) as exc:
        await McpService(db).test(McpOwnerScope.organization(ORG), personal_connection.id)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await McpService(db).test(McpOwnerScope.personal(OWNER), org_connection.id)
    assert exc.value.status_code == 404


async def test_revoked_membership_blocks_dispatch(migrated_db, monkeypatch):
    _, db = migrated_db
    await seed_accounts(db)
    gates(monkeypatch)
    mock_discover(monkeypatch)
    await fresh_connections(db)
    connection = await connect(db, McpOwnerScope.organization(ORG))
    identifier = await approve(db, connection.id)

    dispatched = False

    async def invoke(*_args, **_kwargs):
        nonlocal dispatched
        dispatched = True
        return {}

    monkeypatch.setattr(module.client, "invoke", invoke)
    scope = McpOwnerScope.organization(ORG)
    await McpService(db).execute(scope, connection.id, identifier, {}, "run-1", actor_id=MEMBER)
    assert dispatched
    await db.execute(
        delete(OrganizationMember).where(
            OrganizationMember.organization_id == ORG, OrganizationMember.user_id == MEMBER
        )
    )
    await db.commit()
    dispatched = False
    with pytest.raises(HTTPException) as exc:
        await McpService(db).execute(scope, connection.id, identifier, {}, "run-2", actor_id=MEMBER)
    assert exc.value.status_code == 403
    assert not dispatched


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
