"""Personal MCP connection lifecycle; no external writes are exposed."""

import asyncio
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.capabilities import require_capability_enabled
from backend.modules.capabilities.models import IntegrationDefinition, TenantIntegration
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.integrations.credentials import mcp_credential_cipher
from backend.modules.integrations.service import IntegrationRegistry
from backend.modules.mcp import client
from backend.modules.mcp.configuration import _CATALOG_LOCK, effective_catalog
from backend.modules.mcp.errors import McpErrorKind, McpFailure, remote_error
from backend.modules.mcp.metrics import audit_failures, health_failures, tool_failures
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.policy import require_remote
from backend.modules.mcp.registry import (
    MAX_ACCOUNTS_PER_SERVER,
    MAX_SERVERS,
    ReadToolPolicy,
    Server,
    descriptor_hash,
    executable_tool,
    revision_catalog,
    servers,
    tool_id,
    tool_revision_hash,
    tool_scopes_allowed,
)
from backend.modules.mcp.repository import McpOwnerScope, McpRepository
from backend.modules.mcp.schemas import (
    AuditPage,
    AuditView,
    ConnectionPage,
    ConnectionView,
    ConnectRequest,
    CredentialUpdateRequest,
    ServerView,
    ToolView,
)


def _personal_scope(owner: McpOwnerScope | str) -> McpOwnerScope:
    scope = McpOwnerScope.coerce(owner)
    if scope.organization_id is not None or scope.kind != "personal":
        raise HTTPException(403, "Organization-owned MCP integrations are not available")
    if scope.actor_id != scope.tenant_id:
        raise HTTPException(403, "Personal MCP connection access denied")
    return scope


MIN_MCP_KEY_LENGTH = 32
logger = logging.getLogger(__name__)

TOKEN_ASCII_MIN = 33
TOKEN_ASCII_MAX = 126

ORGANIZATION_MANAGER_ROLES = frozenset({"owner", "admin"})

__all__ = ["McpOwnerScope", "McpService", "resolve_owner_scope"]


async def resolve_owner_scope(
    db: AsyncSession,
    actor_id: str,
    organization_id: str | None,
    *,
    manage: bool = False,
) -> McpOwnerScope:
    """Resolve the owner scope of a request from the authenticated principal.

    A client-selected organization is only trusted after confirming current
    membership; management operations additionally require an owner/admin role.
    The organization feature stays disabled until its acceptance gate passes.
    """
    if organization_id is None:
        return McpOwnerScope.personal(actor_id)
    if not settings.AI_MCP_ORGANIZATION_INTEGRATIONS:
        raise HTTPException(403, "Organization-owned MCP integrations are disabled")
    membership = await OrganizationsRepository(db).get_membership(organization_id, actor_id)
    if membership is None:
        raise HTTPException(403, "Organization access denied")
    if manage and membership.role not in ORGANIZATION_MANAGER_ROLES:
        raise HTTPException(
            403, "Organization integration management requires an owner or admin role"
        )
    return McpOwnerScope.organization(organization_id, actor_id=actor_id)


@dataclass(frozen=True)
class McpExecutionSnapshot:
    connection_id: str
    owner: McpOwnerScope
    generation: int
    server_fingerprint: str
    descriptor_hash: str
    credential_fingerprint: str


@dataclass(slots=True)
class _PendingDispatch:
    task: asyncio.Task
    dispatched: bool = False


_PENDING: dict[str, dict[str, _PendingDispatch]] = {}


def _cancel_pending(cid: str) -> None:
    # Process-local signal shortens queue waits; database revalidation remains
    # authoritative across workers and after a request has been dispatched.
    for operation in _PENDING.get(cid, {}).values():
        if not operation.dispatched and operation.task is not asyncio.current_task():
            operation.task.cancel()


def _credential_fingerprint(integration: TenantIntegration) -> str:
    return hashlib.sha256((integration.encrypted_credentials or "").encode()).hexdigest()


def _find_approved_tool(
    row: McpConnection, cid: str, identifier: str, server: Server
) -> dict | None:
    for item in row.catalog:
        if tool_id(cid, item) == identifier and executable_tool(server, item):
            return item
    return None


class McpService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = McpRepository(db)

    def integrations(self) -> IntegrationRegistry:
        return IntegrationRegistry(self.db, mcp_credential_cipher())

    async def catalog(self) -> dict[str, Server]:
        try:
            return await effective_catalog(self.db, servers())
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "Invalid administrator MCP configuration") from exc

    async def server_for(self, row: McpConnection) -> Server:
        catalog = await self.catalog()
        server = catalog.get(row.server_name)
        if not server or server.endpoint_hash != row.endpoint_hash:
            raise HTTPException(409, "Server configuration changed; disconnect and reconnect")
        return server

    async def server_views(self) -> list[ServerView]:
        catalog = await self.catalog()
        return [
            ServerView(
                name=s.name,
                host=urlsplit(s.endpoint).netloc,
                auth=s.auth,
                display_name=s.display_name,
                description=s.description,
                setup_url=s.setup_url,
                capabilities=sorted(s.capabilities),
            )
            for s in catalog.values()
        ]

    async def rotate_credentials(  # noqa: PLR0915 - explicit fenced credential lifecycle
        self, owner: McpOwnerScope | str, cid: str, payload: CredentialUpdateRequest
    ) -> ConnectionView:
        scope = _personal_scope(owner)
        require_remote()
        row = await self.owned(scope, cid)
        server = await self.server_for(row)
        generation = row.generation
        integration_id = row.integration_id
        token = payload.bearer_token.get_secret_value() if payload.bearer_token else ""
        if (server.auth == "bearer") != bool(token) or any(
            ord(c) < TOKEN_ASCII_MIN or ord(c) > TOKEN_ASCII_MAX for c in token
        ):
            raise HTTPException(
                422, "Supply a valid bearer token only for bearer-authenticated servers"
            )
        registry = self.integrations()
        candidate = {"Authorization": f"Bearer {token}"} if token else {}
        server_fingerprint = server.endpoint_hash
        credential_fingerprint = await self.db.scalar(
            select(TenantIntegration.encrypted_credentials).where(
                TenantIntegration.id == integration_id,
                TenantIntegration.tenant_id == scope.tenant_id,
                TenantIntegration.status == "active",
                TenantIntegration.installed_by_user_id == scope.actor_id,
                TenantIntegration.provider_account_id == row.provider_account_id,
            )
        )
        if credential_fingerprint is None:
            raise HTTPException(403, "MCP credential binding is unavailable")
        original_credentials = hashlib.sha256((credential_fingerprint or "").encode()).hexdigest()
        # Release the transaction before the remote verification call.
        await self.db.rollback()

        async def revalidate() -> None:
            await self._revalidate_health_operation(
                scope,
                cid,
                generation,
                integration_id,
                original_credentials,
                server_fingerprint,
            )

        try:
            catalog = await client.discover(
                server,
                candidate,
                timeout_seconds=settings.AI_MCP_CONNECT_TIMEOUT_SECONDS,
                principal=scope.actor_id or scope.tenant_id,
                before_session=revalidate,
            )
        except Exception as exc:
            raise remote_error(exc) from None
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server_fingerprint:
            raise HTTPException(409, "MCP server configuration changed; retry credential rotation")
        # Canonical lock order: integration before connection.
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": _CATALOG_LOCK}
        )
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server_fingerprint:
            await self.db.rollback()
            raise HTTPException(409, "MCP server configuration changed; retry")
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.id == integration_id,
                TenantIntegration.tenant_id == scope.tenant_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        current = await self.repo.get(scope, cid, lock=True)
        if (
            integration is None
            or current is None
            or current.generation != generation
            or integration.status != "active"
            or _credential_fingerprint(integration) != original_credentials
        ):
            await self.db.rollback()
            raise HTTPException(409, "MCP connection changed; retry")
        revised_catalog = revision_catalog(catalog, current.catalog, account_changed=True)
        integration = await registry.replace_credentials(
            tenant_id=scope.tenant_id,
            integration_id=integration_id,
            user_id=scope.actor_id or scope.tenant_id,
            credentials={"bearer_token": token} if token else {},
            action="mcp.credentials_rotated",
        )
        integration.health_status = "healthy"
        integration.granted_scopes_json = []
        integration.last_checked_at = datetime.now(UTC)
        current.catalog = revised_catalog
        current.approved = []
        current.generation += 1
        current.status = "connected"
        current.error_code = None
        current.discovered_at = datetime.now(UTC)
        current.last_checked_at = datetime.now(UTC)
        result = self.view(current, await self.catalog(), granted_scopes=[])
        await self.db.commit()
        _cancel_pending(cid)
        return result

    @staticmethod
    def _tool_ineligible_reason(
        row: McpConnection, server: Server, item: dict, scopes: list[str] | None
    ) -> str | None:
        if row.status != "connected":
            return (
                "connection is revoked" if row.status == "revoked" else "connection needs attention"
            )
        if scopes is None:
            return "connection credentials are unavailable"
        if not tool_scopes_allowed(server, item["name"], scopes):
            policy = server.read_tool_policies.get(item["name"]) or ReadToolPolicy()
            missing = sorted(set(policy.required_scopes) - set(scopes))
            return f"missing provider scopes: {', '.join(missing)}"
        if client.model_facing_schema(item["schema"]) is None:
            return "tool schema is not supported by the model"
        return None

    def view(
        self,
        row: McpConnection,
        catalog: dict[str, Server],
        *,
        granted_scopes: list[str] | None,
    ) -> ConnectionView:
        server = catalog.get(row.server_name)
        available = bool(server and server.endpoint_hash == row.endpoint_hash)
        credentials_missing = granted_scopes is None and row.status == "connected"
        tools = []
        for item in row.catalog:
            if not (available and server and executable_tool(server, item)):
                continue
            tool_id_value = tool_id(row.id, item)
            policy = server.read_tool_policies.get(item["name"]) or ReadToolPolicy()
            eligible_reason = self._tool_ineligible_reason(row, server, item, granted_scopes)
            tools.append(
                ToolView(
                    id=tool_id_value,
                    name=item["name"],
                    description=item["description"],
                    input_schema=item["schema"],
                    output_schema=item.get("output_schema"),
                    fingerprint=tool_revision_hash(item, server.endpoint_hash),
                    approved=tool_id_value in row.approved,
                    executable=eligible_reason is None,
                    eligible_reason=eligible_reason,
                    version=item.get("version", 1),
                    policy=policy,
                )
            )
        return ConnectionView(
            id=row.id,
            server_name=row.server_name,
            available=available,
            status="unhealthy" if credentials_missing else row.status,
            generation=row.generation,
            discovered_at=row.discovered_at,
            last_checked_at=row.last_checked_at,
            error_code="auth_required" if credentials_missing else row.error_code,
            label=row.label,
            owner_scope="organization" if row.organization_id else "personal",
            tools=tools,
            granted_scopes=granted_scopes or [],
        )

    async def list_connections(self, owner: McpOwnerScope | str) -> list[ConnectionView]:
        scope = _personal_scope(owner)
        catalog = await self.catalog()
        rows = await self.repo.list_with_scopes(scope, preferred=catalog.keys())
        return [self.view(row, catalog, granted_scopes=scopes) for row, scopes in rows]

    async def connection_page(
        self, owner: McpOwnerScope | str, *, archived: bool, cursor: str | None, limit: int
    ) -> ConnectionPage:
        scope = _personal_scope(owner)
        rows = await self.repo.page_with_scopes(
            scope, archived=archived, cursor=cursor, limit=limit + 1
        )
        if rows is None:
            raise HTTPException(404, "Connection page no longer available")
        catalog = await self.catalog()
        page_rows = rows[:limit]
        return ConnectionPage(
            items=[self.view(row, catalog, granted_scopes=scopes) for row, scopes in page_rows],
            next_cursor=page_rows[-1][0].id if len(rows) > limit else None,
        )

    async def activities(
        self, owner: McpOwnerScope | str, cid: str, *, cursor: str | None, limit: int
    ) -> AuditPage:
        scope = _personal_scope(owner)
        connection = await self.owned(scope, cid, allow_revoked=True)
        events = await self.repo.activity_page(
            scope, connection.integration_id, cursor=cursor, limit=limit + 1
        )
        if events is None:
            raise HTTPException(404, "Activity page no longer available")
        allowed = {"count", "dispatched", "operation_id", "reason", "run_id", "stage", "tool_id"}
        return AuditPage(
            items=[
                AuditView(
                    action=event.action,
                    created_at=event.created_at,
                    metadata={
                        key: value
                        for key, value in (event.metadata_json or {}).items()
                        if key in allowed
                    },
                )
                for event in events[:limit]
            ],
            next_cursor=events[limit - 1].id if len(events) > limit else None,
        )

    async def owned(
        self,
        owner: McpOwnerScope | str,
        cid: str,
        *,
        lock: bool = False,
        allow_revoked: bool = False,
    ) -> McpConnection:
        scope = _personal_scope(owner)
        row = await self.repo.get(scope, cid, lock=lock)
        if row is None:
            raise HTTPException(404, "MCP connection not found")
        if row.status == "revoked" and not allow_revoked:
            raise HTTPException(409, "MCP connection is revoked")
        return row

    async def preflight(
        self, owner: McpOwnerScope | str, cid: str
    ) -> tuple[McpConnection, list[str]]:
        """Reject an explicit account before starting a model response."""
        scope = _personal_scope(owner)
        require_remote()
        require_capability_enabled("ai")
        row = await self.repo.refresh(scope, cid)
        if row is None:
            raise HTTPException(404, "MCP connection not found")
        if row.status != "connected":
            raise HTTPException(409, "Selected connection requires review or reconnection")
        server = await self.server_for(row)
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.id == row.integration_id,
                TenantIntegration.tenant_id == scope.tenant_id,
            )
            .execution_options(populate_existing=True)
        )
        if (
            integration is None
            or integration.status != "active"
            or not integration.encrypted_credentials
            or integration.provider_account_id != row.provider_account_id
            or (
                scope.organization_id is None
                and integration.installed_by_user_id != scope.tenant_id
            )
        ):
            raise HTTPException(409, "Selected connection requires review or reconnection")
        # Acting principal must currently belong to the credential tenant scope.
        if scope.organization_id is not None:
            membership = await OrganizationsRepository(db=self.db).get_membership(
                scope.organization_id, scope.actor_id or ""
            )
            if membership is None:
                raise HTTPException(403, "Organization access denied")
        if not any(
            tool_id(cid, item) in row.approved
            and executable_tool(server, item)
            and tool_scopes_allowed(server, item["name"], integration.granted_scopes_json)
            for item in row.catalog
        ):
            raise HTTPException(409, "Selected connection has no approved tools")
        return row, integration.granted_scopes_json

    async def connect(  # noqa: C901, PLR0912, PLR0915
        self, owner: McpOwnerScope | str, payload: ConnectRequest
    ) -> ConnectionView:
        scope = _personal_scope(owner)
        require_remote()
        catalog = await self.catalog()
        server = catalog.get(payload.server_name)
        if not server:
            raise HTTPException(404, "MCP server is not available")
        if payload.reconnect_connection_id is not None:
            target = await self.owned(scope, payload.reconnect_connection_id, allow_revoked=True)
            if target.server_name != server.name or target.status != "revoked":
                raise HTTPException(409, "Reconnect target is unavailable")
        token = payload.bearer_token.get_secret_value() if payload.bearer_token else ""
        if (server.auth == "bearer") != bool(token) or any(
            ord(c) < TOKEN_ASCII_MIN or ord(c) > TOKEN_ASCII_MAX for c in token
        ):
            raise HTTPException(
                422, "Supply a valid bearer token only for bearer-authenticated servers"
            )
        # Verify before persistence. A saved MCP connection is never presented as
        # healthy merely because its local credentials passed validation.
        await self.db.rollback()
        try:

            async def connect_revalidate() -> None:
                """Lightweight revalidation for connect preview: module and server config.

                No persisted connection row exists yet, so only check platform
                policy and server catalog configuration before remote I/O.
                """
                try:
                    require_remote()
                    require_capability_enabled("ai")
                    current_catalog = await self.catalog()
                    current_server = current_catalog.get(server.name)
                    if (
                        current_server is None
                        or current_server.endpoint_hash != server.endpoint_hash
                    ):
                        raise HTTPException(
                            409, "MCP server configuration changed during connect; retry"
                        )
                except SQLAlchemyError:
                    await self.db.rollback()
                    raise HTTPException(503, "MCP connect verification failed") from None
                finally:
                    await self.db.rollback()

            discovered = await client.discover(
                server,
                {"Authorization": f"Bearer {token}"} if token else {},
                timeout_seconds=settings.AI_MCP_CONNECT_TIMEOUT_SECONDS,
                principal=scope.actor_id or scope.tenant_id,
                before_session=connect_revalidate,
            )
        except Exception as exc:
            await self.db.rollback()
            raise remote_error(exc) from None
        await self.db.rollback()
        try:
            # Lock order: catalog, owner reservation, integration, connection.
            # Both guards are transaction scoped and acquired only after discovery.
            await self.db.execute(
                text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": _CATALOG_LOCK}
            )
            await self.db.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"mcp-connections:{scope.tenant_id}"},
            )
            current_catalog = await self.catalog()
            current_server = current_catalog.get(server.name)
            if current_server is None or current_server.endpoint_hash != server.endpoint_hash:
                raise HTTPException(
                    409, "MCP server configuration changed during verification; retry"
                )
            prior = None
            if payload.reconnect_connection_id is not None:
                prior = await self.repo.get(scope, payload.reconnect_connection_id)
                if prior is None or prior.server_name != server.name or prior.status != "revoked":
                    raise HTTPException(409, "Reconnect target is unavailable")
            elif not settings.AI_MCP_MULTIPLE_ACCOUNTS:
                prior = await self.repo.get_by_server(scope, server.name)
            active_for_server = await self.repo.count_active_for_server(scope, server.name)
            if not settings.AI_MCP_MULTIPLE_ACCOUNTS and active_for_server:
                raise HTTPException(409, "Disconnect the existing connection first")
            if active_for_server >= MAX_ACCOUNTS_PER_SERVER:
                raise HTTPException(409, "Disconnect an existing account before connecting another")
            if await self.repo.count_active(scope) >= MAX_SERVERS:
                raise HTTPException(409, "Disconnect an existing account before connecting another")
            integration = await self._connect_integration(scope, server, token, prior)
            row = await self._activate_connection(
                scope, server, integration.id, prior, discovered, payload.label
            )
            await self.db.flush()
            result = self.view(row, current_catalog, granted_scopes=[])
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            origin = getattr(exc, "orig", None)
            constraint = getattr(origin, "constraint_name", None) or getattr(
                getattr(origin, "__cause__", None), "constraint_name", None
            )
            if constraint in {
                "uq_tenant_integration",
                "uq_tenant_integration_account",
                "uq_mcp_personal_server_account",
                "uq_mcp_organization_server_account",
                "mcp_connections_integration_id_key",
            }:
                raise HTTPException(409, "Connection already exists") from exc
            raise
        except BaseException:
            await self.db.rollback()
            raise
        return result

    async def _connect_integration(
        self,
        scope: McpOwnerScope,
        server: Server,
        token: str,
        prior: McpConnection | None,
    ) -> TenantIntegration:
        registry = self.integrations()
        key = f"mcp:{server.name}"
        await self.db.execute(
            insert(IntegrationDefinition)
            .values(
                id=str(uuid4()),
                key=key,
                name=server.name,
                provider="mcp",
                enabled=True,
                required_scopes_json=[],
                allowed_hosts_json=[urlsplit(server.endpoint).hostname],
                created_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=["key"])
        )
        definition = await self.db.scalar(
            select(IntegrationDefinition).where(IntegrationDefinition.key == key)
        )
        if definition is None or definition.provider != "mcp" or not definition.enabled:
            raise HTTPException(409, "Integration definition is unavailable")
        hostname = urlsplit(server.endpoint).hostname
        if hostname is None:
            raise HTTPException(400, "MCP endpoint requires a hostname")
        hosts = [hostname]
        if definition.allowed_hosts_json != hosts:
            definition.allowed_hosts_json = hosts
        credentials = {"bearer_token": token} if token else {}
        # The account discriminator is stable per account: a reconnect reuses
        # the prior account key, a new account gets a generated connection key.
        account_key = prior.provider_account_id if prior is not None else f"manual-{uuid4().hex}"
        existing = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.tenant_id == scope.tenant_id,
                TenantIntegration.integration_definition_id == definition.id,
                TenantIntegration.provider_account_id == account_key,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing:
            if existing.status != "revoked" or existing.installed_by_user_id != (
                scope.actor_id or scope.tenant_id
            ):
                raise HTTPException(409, "Integration already exists")
            integration = await registry.replace_credentials(
                tenant_id=scope.tenant_id,
                integration_id=existing.id,
                user_id=scope.actor_id or scope.tenant_id,
                credentials=credentials,
                reactivate=True,
                action="mcp.reconnected",
            )
        else:
            integration = await registry.install(
                tenant_id=scope.tenant_id,
                user_id=scope.actor_id or scope.tenant_id,
                definition=definition,
                credentials=credentials,
                scopes=[],
                provider_account_id=account_key,
            )
        integration.granted_scopes_json = []
        return integration

    async def _activate_connection(
        self,
        scope: McpOwnerScope,
        server: Server,
        integration_id: str,
        prior: McpConnection | None,
        catalog: list[dict],
        label: str | None,
    ) -> McpConnection:
        """Called with the integration locked; acquire the connection lock second.

        The account discriminator must match the one used for the credential
        row: a reconnect reuses the prior account key, a new account reuses the
        key just persisted on the integration.
        """
        if prior is not None:
            row = await self.repo.get(scope, prior.id, lock=True)
            if row is None or row.status != "revoked":
                raise HTTPException(409, "Connection changed; retry")
            row.generation += 1
        else:
            row = McpConnection(
                id=str(uuid4()),
                owner_id=scope.tenant_id if scope.organization_id is None else None,
                organization_id=scope.organization_id,
                integration_id=integration_id,
                server_name=server.name,
            )
            self.db.add(row)
        integration = await self.db.get(TenantIntegration, integration_id)
        if integration is None or not integration.provider_account_id:
            raise HTTPException(409, "Integration account changed; retry")
        if prior is not None and row.integration_id != integration_id:
            raise HTTPException(409, "Reconnect credential binding changed; retry")
        row.provider_account_id = integration.provider_account_id
        row.label = label
        row.endpoint_hash = server.endpoint_hash
        row.catalog = revision_catalog(
            catalog, row.catalog or [], account_changed=prior is not None
        )
        row.approved = []
        row.status = "connected"
        row.error_code = None
        row.discovered_at = row.last_checked_at = datetime.now(UTC)
        return row

    async def headers(
        self, owner: McpOwnerScope | str, row: McpConnection, server: Server
    ) -> dict[str, str]:
        scope = _personal_scope(owner)
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.id == row.integration_id,
                TenantIntegration.tenant_id == scope.tenant_id,
                TenantIntegration.installed_by_user_id == scope.actor_id,
                TenantIntegration.provider_account_id == row.provider_account_id,
                TenantIntegration.status == "active",
            )
            .execution_options(populate_existing=True)
        )
        if integration is None:
            raise HTTPException(403, "MCP credential binding is unavailable")
        credentials = await self.integrations().credentials(
            tenant_id=scope.tenant_id, integration_id=row.integration_id
        )
        token = credentials.get("bearer_token")
        if server.auth == "bearer" and not token:
            raise HTTPException(409, "Connection credentials missing")
        return {"Authorization": f"Bearer {token}"} if token and server.auth == "bearer" else {}

    async def _reserve_health_attempt(
        self, owner: McpOwnerScope | str, cid: str, generation: int
    ) -> int:
        attempt = await self.repo.reserve_health_attempt(owner, cid, generation)
        if attempt is None:
            await self.db.rollback()
            raise HTTPException(409, "MCP connection changed; retry")
        await self.db.commit()
        return attempt

    async def _revalidate_health_operation(
        self,
        owner: McpOwnerScope | str,
        cid: str,
        generation: int,
        integration_id: str,
        credential_fingerprint: str,
        server_fingerprint: str,
    ) -> None:
        """Re-check policy and account state immediately before remote I/O.

        Runs after admission, which may queue: a revocation, credential
        rotation or an deployment capability disable that lands while the
        request was waiting must still block the network operation. The
        read-only transaction is released before the caller opens the session.
        """
        scope = _personal_scope(owner)
        try:
            require_remote()
            require_capability_enabled("ai")
            row = await self.repo.refresh(scope, cid)
            catalog = await self.catalog()
            server = catalog.get(row.server_name) if row is not None else None
            integration = await self.db.scalar(
                select(TenantIntegration)
                .where(
                    TenantIntegration.id == integration_id,
                    TenantIntegration.tenant_id == scope.tenant_id,
                )
                .execution_options(populate_existing=True)
            )
            if row is None or server is None or integration is None:
                raise HTTPException(409, "MCP connection changed; retry")
            if (
                server.endpoint_hash != server_fingerprint
                or row.endpoint_hash != server_fingerprint
                or row.status == "revoked"
                or row.generation != generation
                or row.integration_id != integration_id
            ):
                raise HTTPException(409, "MCP connection changed; retry")
            if (
                integration.status != "active"
                or integration.installed_by_user_id != scope.actor_id
                or integration.provider_account_id != row.provider_account_id
                or _credential_fingerprint(integration) != credential_fingerprint
            ):
                raise HTTPException(409, "MCP connection changed; retry")
        except SQLAlchemyError:
            await self.db.rollback()
            raise HTTPException(503, "MCP connection verification failed") from None
        finally:
            await self.db.rollback()

    async def discover(  # noqa: C901, PLR0915
        self, owner: str, cid: str
    ) -> ConnectionView:
        owner = _personal_scope(owner).tenant_id
        require_remote()
        row = await self.owned(owner, cid)
        server = await self.server_for(row)
        registry = self.integrations()
        generation = row.generation
        integration_id = row.integration_id
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.id == integration_id,
                TenantIntegration.tenant_id == owner,
            )
            .execution_options(populate_existing=True)
        )
        if integration is None or integration.status != "active":
            raise HTTPException(403, "MCP integration was revoked")
        credential_fingerprint = _credential_fingerprint(integration)
        approved = row_approvals = list(row.approved)
        previous = list(row.catalog)
        server_fingerprint = server.endpoint_hash
        headers = await self.headers(owner, row, server)
        attempt = await self._reserve_health_attempt(owner, cid, generation)

        async def revalidate() -> None:
            await self._revalidate_health_operation(
                owner,
                cid,
                generation,
                integration_id,
                credential_fingerprint,
                server_fingerprint,
            )

        try:
            catalog = await client.discover(
                server, headers, principal=owner, before_session=revalidate
            )
        except Exception as exc:
            error = remote_error(exc)
            if not isinstance(error, McpFailure):
                # Authorization guards do not imply a remote health failure.
                await self.db.rollback()
                raise error from None
            health_failures.labels(reason=error.reason.value).inc()
            if error.reason in {McpErrorKind.RATE_LIMITED, McpErrorKind.UNAVAILABLE}:
                await self.db.rollback()
                raise error from None
            if await self.repo.invalidate_failure_if_current(
                owner=owner,
                connection_id=cid,
                generation=generation,
                attempt=attempt,
                server_fingerprint=server_fingerprint,
                error_code=error.reason.value,
                invalidate_tool_ids=None,
                increment_generation=False,
            ):
                await self._audit_safely(
                    registry, owner, integration_id, "mcp.discovery_failed", {}
                )
            else:
                await self.db.rollback()
            raise error from None
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": _CATALOG_LOCK}
        )
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server_fingerprint:
            await self.db.rollback()
            raise HTTPException(409, "MCP server configuration changed during discovery; retry")
        catalog = revision_catalog(catalog, previous)
        reviewed = {
            item["name"]: descriptor_hash(item)
            for item in previous
            if executable_tool(current_server, item)
        }
        unchanged = {
            tool_id(cid, item)
            for item in catalog
            if executable_tool(current_server, item)
            and reviewed.get(item["name"]) == descriptor_hash(item)
        }
        approved = [identifier for identifier in approved if identifier in unchanged]
        changed = {item["name"]: item for item in catalog} != {
            item["name"]: item for item in previous
        } or set(approved) != set(row_approvals)
        now = datetime.now(UTC)
        if not await self.repo.update_catalog_if_current(
            owner=owner,
            connection_id=cid,
            generation=generation,
            attempt=attempt,
            changed=changed,
            catalog=catalog,
            approved=approved,
            now=now,
        ):
            await self.db.rollback()
            raise HTTPException(409, "MCP connection changed during discovery; retry")
        await registry.audit(
            owner, integration_id, owner, "mcp.discovered", {"count": len(catalog)}
        )
        await self.db.commit()
        if changed:
            _cancel_pending(cid)
        current = await self.repo.refresh(owner, cid)
        if current is None:
            raise HTTPException(409, "MCP connection was revoked during discovery")
        return self.view(
            current, await self.catalog(), granted_scopes=await self.repo.granted_scopes(owner, cid)
        )

    async def test(  # noqa: C901, PLR0912, PLR0915
        self, owner: str, cid: str
    ) -> ConnectionView:
        owner = _personal_scope(owner).tenant_id
        """Verify credentials and initialize/list tools without changing consent."""
        require_remote()
        row = await self.owned(owner, cid)
        server = await self.server_for(row)
        registry = self.integrations()
        headers = await self.headers(owner, row, server)
        generation = row.generation
        integration_id = row.integration_id
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.id == integration_id,
                TenantIntegration.tenant_id == owner,
            )
            .execution_options(populate_existing=True)
        )
        if integration is None or integration.status != "active":
            raise HTTPException(403, "MCP integration was revoked")
        credential_fingerprint = _credential_fingerprint(integration)
        server_fingerprint = server.endpoint_hash
        previous_catalog = list(row.catalog)
        attempt = await self._reserve_health_attempt(owner, cid, generation)

        async def revalidate() -> None:
            await self._revalidate_health_operation(
                owner,
                cid,
                generation,
                integration_id,
                credential_fingerprint,
                server_fingerprint,
            )

        try:
            fetched = await client.discover(
                server, headers, principal=owner, before_session=revalidate
            )
        except Exception as exc:
            error = remote_error(exc)
            if not isinstance(error, McpFailure):
                # Authorization guards do not imply a remote health failure.
                await self.db.rollback()
                raise error from None
            health_failures.labels(reason=error.reason.value).inc()
            if error.reason in {McpErrorKind.RATE_LIMITED, McpErrorKind.UNAVAILABLE}:
                await self.db.rollback()
                raise error from None
            if await self.repo.invalidate_failure_if_current(
                owner=owner,
                connection_id=cid,
                generation=generation,
                attempt=attempt,
                server_fingerprint=server_fingerprint,
                error_code=error.reason.value,
                invalidate_tool_ids=None,
                increment_generation=False,
            ):
                await self._audit_safely(
                    registry, owner, integration_id, "mcp.connection_test_failed", {}
                )
            else:
                await self.db.rollback()
            raise error from None
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": _CATALOG_LOCK}
        )
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server_fingerprint:
            await self.db.rollback()
            raise HTTPException(409, "MCP server configuration changed during verification; retry")
        old_by_name = {
            item["name"]: descriptor_hash(item)
            for item in previous_catalog
            if not item.get("removed")
        }
        fresh_by_name = {item["name"]: descriptor_hash(item) for item in fetched}
        if old_by_name != fresh_by_name:
            changed_names = {
                name
                for name in set(old_by_name) | set(fresh_by_name)
                if old_by_name.get(name) != fresh_by_name.get(name)
            }
            if (
                len(set(old_by_name) - set(fresh_by_name)) > 0
                or len(set(fresh_by_name) - set(old_by_name)) > 0
            ):
                invalidate_tool_ids: list[str] = []
            else:
                invalidate_tool_ids = [
                    tool_id(cid, item) for item in previous_catalog if item["name"] in changed_names
                ]
            if await self.repo.invalidate_failure_if_current(
                owner=owner,
                connection_id=cid,
                generation=generation,
                attempt=attempt,
                server_fingerprint=server_fingerprint,
                error_code=McpErrorKind.STALE_CATALOG.value,
                invalidate_tool_ids=invalidate_tool_ids,
                increment_generation=True,
            ):
                await registry.audit(
                    owner,
                    integration_id,
                    owner,
                    "mcp.connection_test_failed",
                    {"count": len(invalidate_tool_ids), "reason": "stale_catalog"},
                )
                await self.db.commit()
            else:
                await self.db.rollback()
                raise HTTPException(
                    409, "MCP connection changed during catalog verification; retry"
                )
            current = await self.repo.refresh(owner, cid)
            if current is None:
                raise HTTPException(409, "MCP connection was revoked")
            return self.view(
                current,
                await self.catalog(),
                granted_scopes=await self.repo.granted_scopes(owner, cid),
            )
        if not await self.repo.update_health_if_current(
            owner, cid, generation, attempt, status="connected", error_code=None
        ):
            await self.db.rollback()
            raise HTTPException(409, "MCP connection changed during verification; retry")
        current = await self.repo.refresh(owner, cid)
        if current is None:
            raise HTTPException(409, "MCP connection was revoked")
        result = self.view(
            current, await self.catalog(), granted_scopes=await self.repo.granted_scopes(owner, cid)
        )
        await registry.audit(owner, integration_id, owner, "mcp.connection_tested", {})
        await self.db.commit()
        return result

    async def consent(self, owner: str, cid: str, ids: list[str], version: int) -> ConnectionView:
        owner = _personal_scope(owner).tenant_id
        row = await self.owned(owner, cid, lock=True)
        if row.generation != version:
            await self.db.rollback()
            raise HTTPException(409, "Tool catalog changed; refresh before saving approvals")
        server = await self.server_for(row)
        scopes = await self.repo.granted_scopes(owner, cid)
        # New consent: only allow adding tools that are executable and scope-eligible.
        # Unchecking/revoking is always allowed, even if the token is stale.
        previously_approved = set(row.approved)
        to_add = set(ids) - previously_approved
        valid = {
            tool_id(cid, item)
            for item in row.catalog
            if executable_tool(server, item)
            and self._tool_ineligible_reason(row, server, item, scopes) is None
        }
        if not to_add <= valid:
            await self.db.rollback()
            raise HTTPException(422, "Unknown or scope-ineligible tool")
        row.approved = sorted(set(ids))
        row.generation += 1
        await self.integrations().audit(
            owner, row.integration_id, owner, "mcp.consent_changed", {"count": len(row.approved)}
        )
        result = self.view(row, await self.catalog(), granted_scopes=scopes)
        await self.db.commit()
        _cancel_pending(cid)
        return result

    async def disconnect(self, owner: str, cid: str) -> None:
        owner = _personal_scope(owner).tenant_id
        row = await self.owned(owner, cid, allow_revoked=True)
        integration_id = row.integration_id
        # Canonical lock order: integration before connection, matching rotation.
        await self.db.execute(
            select(TenantIntegration)
            .where(
                TenantIntegration.id == integration_id,
                TenantIntegration.tenant_id == owner,
            )
            .with_for_update()
        )
        current = await self.repo.get(owner, cid, lock=True)
        if current is None:
            raise HTTPException(404, "MCP connection not found")
        # Revocation never needs the encryption key or a remote connection.
        await IntegrationRegistry(self.db).revoke(
            tenant_id=owner, integration_id=integration_id, user_id=owner
        )
        current.status = "revoked"
        current.approved = []
        current.generation += 1
        await self.db.commit()
        _cancel_pending(cid)

    async def _verify_execution(
        self,
        owner: str,
        cid: str,
        identifier: str,
        snapshot: McpExecutionSnapshot,
        integration_id: str | None = None,
        *,
        lock: bool = False,
    ) -> tuple[McpConnection, Server, dict]:
        owner = _personal_scope(owner).tenant_id
        require_remote()
        require_capability_enabled("ai")
        if lock and integration_id is not None:
            await self.db.execute(
                text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": _CATALOG_LOCK}
            )
            # Canonical lock order: integration before connection. The terminal
            # fence also inserts an audit row whose foreign key takes a
            # key-share on the integration, so both locks must be held by the
            # fence before any flush; a concurrent disconnect then serializes
            # after the fence instead of deadlocking against the audit insert.
            await self.db.scalar(
                select(TenantIntegration)
                .where(
                    TenantIntegration.id == integration_id,
                    TenantIntegration.tenant_id == owner,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        row = (
            await self.repo.get(owner, cid, lock=True)
            if lock
            else await self.repo.refresh(owner, cid)
        )
        if (
            row is None
            or row.status != "connected"
            or row.generation != snapshot.generation
            or identifier not in row.approved
            or (integration_id is not None and row.integration_id != integration_id)
        ):
            raise HTTPException(403, "MCP approval was revoked")
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(TenantIntegration.id == row.integration_id, TenantIntegration.tenant_id == owner)
            .execution_options(populate_existing=True)
        )
        if (
            integration is None
            or integration.status != "active"
            or integration.installed_by_user_id != owner
            or integration.provider_account_id != row.provider_account_id
            or _credential_fingerprint(integration) != snapshot.credential_fingerprint
            or (integration_id is not None and integration.id != integration_id)
        ):
            raise HTTPException(403, "MCP integration was revoked")
        server = (await self.catalog()).get(row.server_name)
        if (
            server is None
            or server.endpoint_hash != snapshot.server_fingerprint
            or row.endpoint_hash != snapshot.server_fingerprint
        ):
            raise HTTPException(409, "MCP server configuration changed during execution")
        expected = _find_approved_tool(row, cid, identifier, server)
        if (
            expected is None
            or tool_revision_hash(expected, server.endpoint_hash) != snapshot.descriptor_hash
        ):
            raise HTTPException(409, "MCP tool schema changed; rediscover and approve")
        if not tool_scopes_allowed(server, expected["name"], integration.granted_scopes_json):
            raise HTTPException(403, "MCP account is missing required scopes")
        return row, server, expected

    async def execute(  # noqa: C901, PLR0912, PLR0913, PLR0915
        self,
        owner: str,
        cid: str,
        identifier: str,
        arguments: dict,
        run_id: str,
        *,
        expected_descriptor_hash: str | None = None,
        idempotency_key: str | None = None,
        _approval_id: str | None = None,
    ) -> dict:
        owner = _personal_scope(owner).tenant_id
        require_remote()
        row = await self.owned(owner, cid)
        server = await self.server_for(row)
        expected = next(
            (
                item
                for item in row.catalog
                if tool_id(cid, item) == identifier and executable_tool(server, item)
            ),
            None,
        )
        if expected is None or identifier not in row.approved:
            raise HTTPException(403, "MCP tool is not approved")
        if (
            expected_descriptor_hash is not None
            and tool_revision_hash(expected, server.endpoint_hash) != expected_descriptor_hash
        ):
            raise HTTPException(409, "MCP tool revision changed; review the workflow")
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(TenantIntegration.id == row.integration_id, TenantIntegration.tenant_id == owner)
            .execution_options(populate_existing=True)
        )
        if integration is None or integration.status != "active":
            raise HTTPException(403, "MCP integration was revoked")
        snapshot = McpExecutionSnapshot(
            connection_id=cid,
            owner=McpOwnerScope.personal(owner),
            generation=row.generation,
            server_fingerprint=server.endpoint_hash,
            descriptor_hash=tool_revision_hash(expected, server.endpoint_hash),
            credential_fingerprint=_credential_fingerprint(integration),
        )
        registry = self.integrations()
        operation_id = uuid4().hex
        metadata: dict[str, object] = {
            "tool_id": identifier,
            "run_id": run_id,
            "operation_id": operation_id,
            "stage": "pre_session",
        }
        integration_id = row.integration_id
        headers = await self.headers(owner, row, server)
        await self.db.rollback()
        try:
            # Persist the attempt in a short transaction; no row lock survives remote I/O.
            # A durable attempt is a precondition for any network dispatch.
            await registry.audit(owner, integration_id, owner, "mcp.call_attempt", metadata)
            await self.db.commit()
            _, server, expected = await self._verify_execution(
                owner, cid, identifier, snapshot, integration_id
            )
        except HTTPException:
            await self._audit_safely(
                registry, owner, integration_id, "mcp.call_cancelled", metadata
            )
            raise
        except asyncio.CancelledError:
            await self.db.rollback()
            await asyncio.shield(
                self._audit_safely(registry, owner, integration_id, "mcp.call_cancelled", metadata)
            )
            raise
        except SQLAlchemyError:
            # A non-HTTP database failure before dispatch must never surface as a
            # raw 500 or proceed to remote I/O.
            audit_failures.inc()
            await self.db.rollback()
            raise HTTPException(503, "MCP execution is unavailable") from None
        # Release the database transaction before the remote operation.
        await self.db.rollback()
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("MCP execution requires an asyncio task")
        operation = _PendingDispatch(task)
        _PENDING.setdefault(cid, {})[operation_id] = operation

        async def revalidate() -> None:
            try:
                await self._verify_execution(owner, cid, identifier, snapshot, integration_id)
            except SQLAlchemyError:
                await self.db.rollback()
                raise HTTPException(503, "MCP authorization check failed") from None
            finally:
                await self.db.rollback()

        async def before_dispatch() -> None:
            await revalidate()
            metadata["stage"] = "dispatch_started"

        async def mark_dispatched() -> None:
            operation.dispatched = True
            metadata["dispatched"] = True

        try:
            result = await client.invoke(
                server,
                headers,
                expected,
                arguments,
                before_session=revalidate,
                before_dispatch=before_dispatch,
                on_dispatch=mark_dispatched,
                principal=owner,
                idempotency_key=idempotency_key,
            )
        except asyncio.CancelledError:
            # After dispatch the remote call may already have been delivered;
            # cancellation is an unknown receipt, never proof of undo.
            await self._audit_safely(
                registry,
                owner,
                integration_id,
                "mcp.call_dispatch_unknown" if operation.dispatched else "mcp.call_cancelled",
                metadata,
            )
            raise
        except Exception as exc:
            error = remote_error(exc)
            await self.db.rollback()
            if isinstance(error, McpFailure):
                try:
                    if error.reason in {
                        McpErrorKind.STALE_CATALOG,
                        McpErrorKind.AUTH_REQUIRED,
                        McpErrorKind.FORBIDDEN,
                    }:
                        await self.repo.invalidate_failure_if_current(
                            owner=owner,
                            connection_id=cid,
                            generation=snapshot.generation,
                            attempt=None,
                            server_fingerprint=snapshot.server_fingerprint,
                            error_code=error.reason.value,
                            invalidate_tool_ids=[identifier]
                            if error.reason == McpErrorKind.STALE_CATALOG
                            else None,
                            increment_generation=error.reason == McpErrorKind.STALE_CATALOG,
                        )
                except SQLAlchemyError:
                    audit_failures.inc()
                    await self.db.rollback()
                await self._audit_call_error(registry, owner, integration_id, metadata, error)
            else:
                await self._audit_safely(
                    registry, owner, integration_id, "mcp.call_cancelled", metadata
                )
            raise error from None
        finally:
            _PENDING.get(cid, {}).pop(operation_id, None)
            if not _PENDING.get(cid):
                _PENDING.pop(cid, None)
        # Fenced terminal transaction: authorize the result and commit the
        # success audit under the connection row lock in one short transaction,
        # so revocation cannot interleave between the final check and the audit.
        # No network I/O occurs while the lock is held.
        await self.db.rollback()
        try:
            current, _, _ = await self._verify_execution(
                owner, cid, identifier, snapshot, integration_id, lock=True
            )
            metadata["stage"] = "result_received"
            await registry.audit(
                owner, current.integration_id, owner, "mcp.call_succeeded", metadata
            )
            await self.db.commit()
        except HTTPException:
            await self.db.rollback()
            metadata["stage"] = "result_withheld"
            await self._audit_safely(
                registry, owner, integration_id, "mcp.call_result_withheld", metadata
            )
            raise
        except asyncio.CancelledError:
            await self.db.rollback()
            metadata["stage"] = "result_withheld"
            await asyncio.shield(
                self._audit_safely(
                    registry, owner, integration_id, "mcp.call_result_withheld", metadata
                )
            )
            raise
        except SQLAlchemyError:
            # A terminal audit that could not be durably committed withholds the
            # result; no successful event is emitted for an unverified outcome.
            audit_failures.inc()
            await self.db.rollback()
            metadata["stage"] = "result_withheld"
            if not await self._audit_safely(
                registry, owner, integration_id, "mcp.call_result_withheld", metadata
            ):
                raise McpFailure(McpErrorKind.UNAVAILABLE) from None
            raise McpFailure(McpErrorKind.UNAVAILABLE) from None
        return result

    async def _audit_call_error(
        self,
        registry: IntegrationRegistry,
        owner: str,
        integration_id: str,
        metadata: dict,
        error: McpFailure,
    ) -> None:
        tool_failures.labels(reason=error.reason.value).inc()
        uncertain = metadata.get("dispatched") and error.reason in {
            McpErrorKind.TIMEOUT,
            McpErrorKind.UNAVAILABLE,
            McpErrorKind.PROTOCOL_ERROR,
        }
        await self._audit_safely(
            registry,
            owner,
            integration_id,
            "mcp.call_dispatch_unknown" if uncertain else "mcp.call_failed",
            {**metadata, "reason": error.reason.value},
        )

    async def _audit_safely(
        self,
        registry: IntegrationRegistry,
        owner: str,
        integration_id: str,
        action: str,
        metadata: dict,
    ) -> bool:
        try:
            await registry.audit(owner, integration_id, owner, action, metadata)
            await self.db.commit()
            return True
        except Exception:
            audit_failures.inc()
            logger.warning("MCP audit persistence failed")
            # Audit failure must not replace the original remote/cancellation error.
            try:
                await self.db.rollback()
            except SQLAlchemyError:
                logger.warning("MCP audit rollback failed")
            return False
