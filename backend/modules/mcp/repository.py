from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.mcp.models import McpConnection
from backend.modules.capabilities.models import IntegrationAuditEvent


class McpRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list(self, owner_id: str) -> list[McpConnection]:
        return list(await self.db.scalars(select(McpConnection).where(McpConnection.owner_id == owner_id).order_by(McpConnection.created_at).limit(32)))

    async def get(self, owner_id: str, connection_id: str, *, lock: bool = False) -> McpConnection | None:
        stmt = select(McpConnection).where(McpConnection.owner_id == owner_id, McpConnection.id == connection_id)
        if lock:
            stmt = stmt.with_for_update()
        return await self.db.scalar(stmt)

    async def activity(self, owner_id: str, integration_id: str) -> list[IntegrationAuditEvent]:
        return list(await self.db.scalars(select(IntegrationAuditEvent).where(
            IntegrationAuditEvent.tenant_id == owner_id,
            IntegrationAuditEvent.integration_id == integration_id,
        ).order_by(IntegrationAuditEvent.created_at.desc()).limit(50)))
