"""Personal MCP connection lifecycle; no external writes are exposed."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.capabilities.models import IntegrationDefinition, TenantIntegration
from backend.modules.integrations.credentials import mcp_credential_cipher
from backend.modules.integrations.service import IntegrationRegistry
from backend.modules.mcp import client
from backend.modules.mcp.configuration import effective_catalog
from backend.modules.mcp.metrics import audit_failures
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.policy import require_remote
from backend.modules.mcp.registry import (
    Server,
    descriptor_hash,
    revision_catalog,
    servers,
    tool_id,
)
from backend.modules.mcp.repository import McpRepository
from backend.modules.mcp.schemas import (
    ConnectionView,
    ConnectRequest,
    CredentialUpdateRequest,
    ServerView,
    ToolView,
)

MIN_MCP_KEY_LENGTH = 32
logger = logging.getLogger(__name__)

TOKEN_ASCII_MIN = 33
TOKEN_ASCII_MAX = 126


@dataclass(frozen=True)
class McpExecutionSnapshot:
    connection_id: str
    owner_id: str
    generation: int
    server_fingerprint: str
    descriptor_hash: str


def _find_approved_tool(
    row: McpConnection, cid: str, identifier: str, server: Server
) -> dict | None:
    for item in row.catalog:
        if tool_id(cid, item) == identifier and item["name"] in server.read_only_tools:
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

    async def rotate_credentials(
        self, owner: str, cid: str, payload: CredentialUpdateRequest
    ) -> ConnectionView:
        require_remote()
        row = await self.owned(owner, cid)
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
        # Release the transaction before the remote verification call.
        await self.db.rollback()
        try:
            catalog = await client.discover(
                server, candidate, timeout_seconds=settings.AI_MCP_CONNECT_TIMEOUT_SECONDS
            )
        except Exception as exc:
            raise HTTPException(502, "New MCP credentials failed verification") from exc
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server_fingerprint:
            raise HTTPException(409, "MCP server configuration changed; retry credential rotation")
        # Canonical lock order: integration before connection.
        integration = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.id == integration_id,
                TenantIntegration.tenant_id == owner,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        current = await self.repo.get(owner, cid, lock=True)
        if (
            integration is None
            or current is None
            or current.generation != generation
            or integration.status != "active"
        ):
            await self.db.rollback()
            raise HTTPException(409, "MCP connection changed; retry")
        integration = await registry.replace_credentials(
            tenant_id=owner,
            integration_id=integration_id,
            user_id=owner,
            credentials={"bearer_token": token} if token else {},
            action="mcp.credentials_rotated",
        )
        integration.health_status = "healthy"
        integration.last_checked_at = datetime.now(UTC)
        current.catalog = revision_catalog(catalog, current.catalog)
        current.approved = []
        current.generation += 1
        current.status = "connected"
        current.error_code = None
        current.discovered_at = datetime.now(UTC)
        current.last_checked_at = datetime.now(UTC)
        result = self.view(current, await self.catalog())
        await self.db.commit()
        return result

    def view(self, row: McpConnection, catalog: dict[str, Server]) -> ConnectionView:
        server = catalog.get(row.server_name)
        available = bool(server and server.endpoint_hash == row.endpoint_hash)
        tools = [
            ToolView(
                id=tool_id(row.id, item),
                name=item["name"],
                description=item["description"],
                approved=tool_id(row.id, item) in row.approved,
                version=item.get("version", 1),
            )
            for item in row.catalog
            if available and server and item["name"] in server.read_only_tools
        ]
        return ConnectionView(
            id=row.id,
            server_name=row.server_name,
            available=available,
            status=row.status,
            generation=row.generation,
            discovered_at=row.discovered_at,
            last_checked_at=row.last_checked_at,
            error_code=row.error_code,
            tools=tools,
        )

    async def owned(
        self, owner: str, cid: str, *, lock: bool = False, allow_revoked: bool = False
    ) -> McpConnection:
        row = await self.repo.get(owner, cid, lock=lock)
        if row is None:
            raise HTTPException(404, "MCP connection not found")
        if row.status == "revoked" and not allow_revoked:
            raise HTTPException(409, "MCP connection is revoked")
        return row

    async def connect(self, owner: str, payload: ConnectRequest) -> ConnectionView:
        require_remote()
        catalog = await self.catalog()
        server = catalog.get(payload.server_name)
        if not server:
            raise HTTPException(404, "MCP server is not available")
        token = payload.bearer_token.get_secret_value() if payload.bearer_token else ""
        if (server.auth == "bearer") != bool(token) or any(
            ord(c) < TOKEN_ASCII_MIN or ord(c) > TOKEN_ASCII_MAX for c in token
        ):
            raise HTTPException(
                422, "Supply a valid bearer token only for bearer-authenticated servers"
            )
        registry = self.integrations()
        # Verify before persistence. A saved MCP connection is never presented as
        # healthy merely because its local credentials passed validation.
        await self.db.rollback()
        try:
            discovered = await client.discover(
                server,
                {"Authorization": f"Bearer {token}"} if token else {},
                timeout_seconds=settings.AI_MCP_CONNECT_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            await self.db.rollback()
            raise HTTPException(502, "MCP server verification failed") from exc
        await self.db.rollback()
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server.endpoint_hash:
            await self.db.rollback()
            raise HTTPException(409, "MCP server configuration changed during verification; retry")
        prior = next(
            (row for row in await self.repo.list(owner) if row.server_name == server.name), None
        )
        if prior is not None and prior.status != "revoked":
            raise HTTPException(409, "Disconnect the existing connection first")
        key = f"mcp:{server.name}"
        # Concurrency-safe shared definition; connection credentials are personal.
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
        credentials = {"bearer_token": token} if token else {}
        existing = await self.db.scalar(
            select(TenantIntegration)
            .where(
                TenantIntegration.tenant_id == owner,
                TenantIntegration.integration_definition_id == definition.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if existing:
            if existing.status != "revoked" or existing.installed_by_user_id != owner:
                raise HTTPException(409, "Integration already exists")
            integration = await registry.replace_credentials(
                tenant_id=owner,
                integration_id=existing.id,
                user_id=owner,
                credentials=credentials,
                reactivate=True,
                action="mcp.reconnected",
            )
        else:
            integration = await registry.install(
                tenant_id=owner,
                user_id=owner,
                definition=definition,
                credentials=credentials,
                scopes=[],
            )
        row = await self._activate_connection(owner, server, integration.id, prior, discovered)
        try:
            await self.db.flush()
            result = self.view(row, catalog)
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            raise HTTPException(409, "Connection already exists") from exc
        return result

    async def _activate_connection(
        self,
        owner: str,
        server: Server,
        integration_id: str,
        prior: McpConnection | None,
        catalog: list[dict],
    ) -> McpConnection:
        """Called with the integration locked; acquire the connection lock second."""
        if prior is not None:
            row = await self.repo.get(owner, prior.id, lock=True)
            if row is None or row.status != "revoked":
                raise HTTPException(409, "Connection changed; retry")
            row.generation += 1
        else:
            row = McpConnection(
                id=str(uuid4()),
                owner_id=owner,
                integration_id=integration_id,
                server_name=server.name,
            )
            self.db.add(row)
        row.endpoint_hash = server.endpoint_hash
        row.catalog = revision_catalog(catalog, row.catalog or [])
        row.approved = []
        row.status = "connected"
        row.error_code = None
        row.discovered_at = row.last_checked_at = datetime.now(UTC)
        return row

    async def headers(self, owner: str, row: McpConnection, server: Server) -> dict[str, str]:
        credentials = await self.integrations().credentials(
            tenant_id=owner, integration_id=row.integration_id
        )
        token = credentials.get("bearer_token")
        if server.auth == "bearer" and not token:
            raise HTTPException(409, "Connection credentials missing")
        return {"Authorization": f"Bearer {token}"} if token and server.auth == "bearer" else {}

    async def discover(self, owner: str, cid: str) -> ConnectionView:
        require_remote()
        row = await self.owned(owner, cid)
        server = await self.server_for(row)
        registry = self.integrations()
        generation = row.generation
        integration_id = row.integration_id
        approved = list(row.approved)
        previous = list(row.catalog)
        server_fingerprint = server.endpoint_hash
        headers = await self.headers(owner, row, server)
        await self.db.rollback()
        try:
            catalog = await client.discover(server, headers)
        except Exception as exc:
            if await self.repo.update_health_if_current(
                owner, cid, generation, status="unhealthy", error_code="discovery_failed"
            ):
                await self.db.commit()
            else:
                await self.db.rollback()
            await self._audit_safely(registry, owner, integration_id, "mcp.discovery_failed", {})
            raise HTTPException(502, "MCP discovery failed; check server and credentials") from exc
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server_fingerprint:
            await self.db.rollback()
            raise HTTPException(409, "MCP server configuration changed during discovery; retry")
        catalog = revision_catalog(catalog, previous)
        unchanged = {
            tool_id(cid, item)
            for item in catalog
            if any(descriptor_hash(item) == descriptor_hash(old) for old in previous)
        }
        approved = [identifier for identifier in approved if identifier in unchanged]
        now = datetime.now(UTC)
        if not await self.repo.update_catalog_if_current(
            owner_id=owner,
            connection_id=cid,
            generation=generation,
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
        current = await self.repo.refresh(owner, cid)
        if current is None:
            raise HTTPException(409, "MCP connection was revoked during discovery")
        return self.view(current, await self.catalog())

    async def test(self, owner: str, cid: str) -> ConnectionView:
        """Verify credentials and initialize/list tools without changing consent."""
        require_remote()
        row = await self.owned(owner, cid)
        server = await self.server_for(row)
        registry = self.integrations()
        headers = await self.headers(owner, row, server)
        generation = row.generation
        integration_id = row.integration_id
        server_fingerprint = server.endpoint_hash
        await self.db.rollback()
        try:
            await client.discover(server, headers)
        except Exception as exc:
            if await self.repo.update_health_if_current(
                owner, cid, generation, status="unhealthy", error_code="verification_failed"
            ):
                await self.db.commit()
            else:
                await self.db.rollback()
            await self._audit_safely(
                registry, owner, integration_id, "mcp.connection_test_failed", {}
            )
            raise HTTPException(502, "MCP server verification failed") from exc
        current_server = (await self.catalog()).get(server.name)
        if current_server is None or current_server.endpoint_hash != server_fingerprint:
            await self.db.rollback()
            raise HTTPException(409, "MCP server configuration changed during verification; retry")
        if not await self.repo.update_health_if_current(
            owner, cid, generation, status="connected", error_code=None
        ):
            await self.db.rollback()
            raise HTTPException(409, "MCP connection changed during verification; retry")
        current = await self.repo.refresh(owner, cid)
        if current is None:
            raise HTTPException(409, "MCP connection was revoked")
        result = self.view(current, await self.catalog())
        await registry.audit(owner, integration_id, owner, "mcp.connection_tested", {})
        await self.db.commit()
        return result

    async def consent(self, owner: str, cid: str, ids: list[str], version: int) -> ConnectionView:
        require_remote()
        row = await self.owned(owner, cid, lock=True)
        if row.generation != version:
            await self.db.rollback()
            raise HTTPException(409, "Tool catalog changed; refresh before saving approvals")
        server = await self.server_for(row)
        valid = {
            tool_id(cid, item) for item in row.catalog if item["name"] in server.read_only_tools
        }
        if not set(ids) <= valid:
            raise HTTPException(422, "Unknown or unavailable tool")
        row.approved = sorted(set(ids))
        row.generation += 1
        await self.integrations().audit(
            owner, row.integration_id, owner, "mcp.consent_changed", {"count": len(row.approved)}
        )
        result = self.view(row, await self.catalog())
        await self.db.commit()
        return result

    async def disconnect(self, owner: str, cid: str) -> None:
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

    async def _verify_execution(
        self,
        owner: str,
        cid: str,
        identifier: str,
        snapshot: McpExecutionSnapshot,
        integration_id: str | None = None,
    ) -> tuple[McpConnection, Server, dict]:
        row = await self.repo.refresh(owner, cid)
        if (
            row is None
            or row.generation != snapshot.generation
            or identifier not in row.approved
            or (integration_id is not None and row.integration_id != integration_id)
        ):
            raise HTTPException(403, "MCP approval was revoked")
        server = (await self.catalog()).get(row.server_name)
        if server is None or server.endpoint_hash != snapshot.server_fingerprint:
            raise HTTPException(409, "MCP server configuration changed during execution")
        expected = _find_approved_tool(row, cid, identifier, server)
        if expected is None or descriptor_hash(expected) != snapshot.descriptor_hash:
            raise HTTPException(409, "MCP tool schema changed; rediscover and approve")
        return row, server, expected

    async def execute(
        self,
        owner: str,
        cid: str,
        identifier: str,
        arguments: dict,
        run_id: str,
        *,
        expected_descriptor_hash: str | None = None,
    ) -> dict:
        require_remote()
        row = await self.owned(owner, cid)
        server = await self.server_for(row)
        expected = next(
            (
                item
                for item in row.catalog
                if tool_id(cid, item) == identifier and item["name"] in server.read_only_tools
            ),
            None,
        )
        if expected is None or identifier not in row.approved:
            raise HTTPException(403, "MCP tool is not approved")
        if (
            expected_descriptor_hash is not None
            and descriptor_hash(expected) != expected_descriptor_hash
        ):
            raise HTTPException(409, "MCP tool revision changed; review the workflow")
        snapshot = McpExecutionSnapshot(
            connection_id=cid,
            owner_id=owner,
            generation=row.generation,
            server_fingerprint=server.endpoint_hash,
            descriptor_hash=descriptor_hash(expected),
        )
        registry = self.integrations()
        metadata = {"tool_id": identifier, "run_id": run_id}
        integration_id = row.integration_id
        headers = await self.headers(owner, row, server)
        await self.db.rollback()
        try:
            # Persist the attempt in a short transaction; no row lock survives into
            # the remote call. The generation check is the dispatch linearization point.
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
        # Release the database transaction before the remote operation.
        await self.db.rollback()
        try:
            result = await client.invoke(server, headers, expected, arguments)
        except asyncio.CancelledError:
            await self._audit_safely(
                registry, owner, integration_id, "mcp.call_cancelled", metadata
            )
            raise
        except Exception as exc:
            await self._audit_safely(registry, owner, integration_id, "mcp.call_failed", metadata)
            raise HTTPException(502, "MCP call failed or approval changed") from exc
        try:
            current, _, _ = await self._verify_execution(owner, cid, identifier, snapshot)
        except HTTPException:
            await self._audit_safely(
                registry, owner, integration_id, "mcp.call_cancelled", metadata
            )
            raise
        await registry.audit(owner, current.integration_id, owner, "mcp.call_succeeded", metadata)
        await self.db.commit()
        return result

    async def _audit_safely(
        self,
        registry: IntegrationRegistry,
        owner: str,
        integration_id: str,
        action: str,
        metadata: dict,
    ) -> None:
        try:
            await registry.audit(owner, integration_id, owner, action, metadata)
            await self.db.commit()
        except Exception:
            audit_failures.inc()
            logger.warning("MCP audit persistence failed")
            # Audit failure must not replace the original remote/cancellation error.
            await self.db.rollback()
