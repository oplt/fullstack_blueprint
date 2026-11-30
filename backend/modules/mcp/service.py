"""Personal MCP connection lifecycle; no external writes are exposed."""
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
from backend.modules.integrations.service import IntegrationRegistry, IntegrationSecretCipher
from backend.modules.mcp import client
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.policy import require_remote
from backend.modules.mcp.registry import Server, servers, tool_id
from backend.modules.mcp.repository import McpRepository
from backend.modules.mcp.schemas import ConnectionView, ConnectRequest, ServerView, ToolView


class McpService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = McpRepository(db)

    def integrations(self) -> IntegrationRegistry:
        key = settings.AI_MCP_CREDENTIAL_KEY.get_secret_value()
        if len(key) < 32:
            raise HTTPException(503, "MCP credential encryption is not configured")
        return IntegrationRegistry(self.db, IntegrationSecretCipher(key))

    @staticmethod
    def catalog() -> dict[str, Server]:
        try:
            return servers()
        except Exception as exc:
            raise HTTPException(503, "Invalid administrator MCP configuration") from exc

    def server_for(self, row: McpConnection) -> Server:
        server = self.catalog().get(row.server_name)
        if not server or server.endpoint_hash != row.endpoint_hash:
            raise HTTPException(409, "Server configuration changed; disconnect and reconnect")
        return server

    def server_views(self) -> list[ServerView]:
        return [ServerView(name=s.name, host=urlsplit(s.endpoint).netloc, auth=s.auth) for s in self.catalog().values()]

    def view(self, row: McpConnection) -> ConnectionView:
        server = self.catalog().get(row.server_name)
        available = bool(server and server.endpoint_hash == row.endpoint_hash)
        tools = [ToolView(id=tool_id(row.id, item), name=item["name"], description=item["description"], approved=tool_id(row.id, item) in row.approved)
                 for item in row.catalog if available and server and item["name"] in server.read_only_tools]
        return ConnectionView(id=row.id, server_name=row.server_name, available=available, discovered_at=row.discovered_at, tools=tools)

    async def owned(self, owner: str, cid: str, *, lock: bool = False) -> McpConnection:
        row = await self.repo.get(owner, cid, lock=lock)
        if row is None:
            raise HTTPException(404, "MCP connection not found")
        return row

    async def connect(self, owner: str, payload: ConnectRequest) -> ConnectionView:
        require_remote()
        server = self.catalog().get(payload.server_name)
        if not server:
            raise HTTPException(404, "MCP server is not available")
        token = payload.bearer_token.get_secret_value() if payload.bearer_token else ""
        if (server.auth == "bearer") != bool(token) or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise HTTPException(422, "Supply a valid bearer token only for bearer-authenticated servers")
        if any(row.server_name == server.name for row in await self.repo.list(owner)):
            raise HTTPException(409, "Disconnect the existing connection first")
        registry = self.integrations()
        key = f"mcp:{server.name}"
        # Concurrency-safe shared definition; connection credentials are personal.
        await self.db.execute(insert(IntegrationDefinition).values(
            id=str(uuid4()), key=key, name=server.name, provider="mcp", enabled=True,
            required_scopes_json=[], allowed_hosts_json=[urlsplit(server.endpoint).hostname],
            created_at=datetime.now(UTC),
        ).on_conflict_do_nothing(index_elements=["key"]))
        definition = await self.db.scalar(select(IntegrationDefinition).where(IntegrationDefinition.key == key))
        if definition is None or definition.provider != "mcp" or not definition.enabled:
            raise HTTPException(409, "Integration definition is unavailable")
        credentials = {"bearer_token": token} if token else {}
        existing = await self.db.scalar(select(TenantIntegration).where(
            TenantIntegration.tenant_id == owner,
            TenantIntegration.integration_definition_id == definition.id,
        ).with_for_update())
        if existing:
            if existing.status != "revoked" or existing.installed_by_user_id != owner:
                raise HTTPException(409, "Integration already exists")
            existing.encrypted_credentials = registry.cipher.encrypt(credentials)
            existing.status = "active"
            existing.revoked_at = None
            existing.health_status = "unknown"
            await registry.audit(owner, existing.id, owner, "mcp.reconnected", {})
            integration = existing
        else:
            integration = await registry.install(tenant_id=owner, user_id=owner, definition=definition, credentials=credentials, scopes=[])
        row = McpConnection(id=str(uuid4()), owner_id=owner, integration_id=integration.id,
                            server_name=server.name, endpoint_hash=server.endpoint_hash, catalog=[], approved=[])
        self.db.add(row)
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            raise HTTPException(409, "Connection already exists") from exc
        return ConnectionView(id=row.id, server_name=server.name, available=True, discovered_at=None, tools=[])

    async def headers(self, owner: str, row: McpConnection, server: Server) -> dict[str, str]:
        credentials = await self.integrations().credentials(tenant_id=owner, integration_id=row.integration_id)
        token = credentials.get("bearer_token")
        if server.auth == "bearer" and not token:
            raise HTTPException(409, "Connection credentials missing")
        return {"Authorization": f"Bearer {token}"} if token and server.auth == "bearer" else {}

    async def discover(self, owner: str, cid: str) -> ConnectionView:
        require_remote()
        row = await self.owned(owner, cid, lock=True)
        server = self.server_for(row)
        registry = self.integrations()
        try:
            catalog = await client.discover(server, await self.headers(owner, row, server))
        except Exception as exc:
            await registry.audit(owner, row.integration_id, owner, "mcp.discovery_failed", {})
            await self.db.commit()
            raise HTTPException(502, "MCP discovery failed; check server and credentials") from exc
        row.catalog = catalog
        row.approved = [x for x in row.approved if x in {tool_id(cid, item) for item in catalog}]
        row.discovered_at = datetime.now(UTC)
        await registry.audit(owner, row.integration_id, owner, "mcp.discovered", {"count": len(catalog)})
        result = self.view(row)
        await self.db.commit()
        return result

    async def consent(self, owner: str, cid: str, ids: list[str]) -> ConnectionView:
        require_remote()
        row = await self.owned(owner, cid, lock=True)
        server = self.server_for(row)
        valid = {tool_id(cid, item) for item in row.catalog if item["name"] in server.read_only_tools}
        if not set(ids) <= valid:
            raise HTTPException(422, "Unknown or unavailable tool")
        row.approved = sorted(set(ids))
        await self.integrations().audit(owner, row.integration_id, owner, "mcp.consent_changed", {"count": len(row.approved)})
        result = self.view(row)
        await self.db.commit()
        return result

    async def disconnect(self, owner: str, cid: str) -> None:
        row = await self.owned(owner, cid, lock=True)
        # Revocation never needs the encryption key or a remote connection.
        await IntegrationRegistry(self.db).revoke(tenant_id=owner, integration_id=row.integration_id, user_id=owner)
        await self.db.delete(row)
        await self.db.commit()

    async def execute(self, owner: str, cid: str, identifier: str, arguments: dict, run_id: str) -> dict:
        require_remote()
        row = await self.owned(owner, cid, lock=True)
        server = self.server_for(row)
        expected = next((item for item in row.catalog if tool_id(cid, item) == identifier and item["name"] in server.read_only_tools), None)
        if expected is None or identifier not in row.approved:
            raise HTTPException(403, "MCP tool is not approved")
        registry = self.integrations()
        metadata = {"tool_id": identifier, "run_id": run_id}
        integration_id = row.integration_id
        try:
            # Persist an attempt before transmitting anything. Lock is reacquired and
            # authorization checked again after this commit.
            await registry.audit(owner, row.integration_id, owner, "mcp.call_attempt", metadata)
            await self.db.commit()
            row = await self.owned(owner, cid, lock=True)
            if identifier not in row.approved or expected not in row.catalog or row.integration_id != integration_id:
                raise HTTPException(403, "MCP approval was revoked")
            server = self.server_for(row)
            result = await client.invoke(server, await self.headers(owner, row, server), expected, arguments)
        except Exception as exc:
            await registry.audit(owner, integration_id, owner, "mcp.call_failed", metadata)
            await self.db.commit()
            raise HTTPException(502, "MCP call failed or approval changed") from exc
        await registry.audit(owner, row.integration_id, owner, "mcp.call_succeeded", metadata)
        await self.db.commit()
        return result
