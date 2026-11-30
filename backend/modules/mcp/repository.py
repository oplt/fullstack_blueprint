from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.capabilities.models import IntegrationAuditEvent
from backend.modules.mcp.models import McpConnection


class McpRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list(self, owner_id: str) -> list[McpConnection]:
        return list(
            await self.db.scalars(
                select(McpConnection)
                .where(McpConnection.owner_id == owner_id)
                .order_by(McpConnection.created_at)
                .limit(32)
            )
        )

    async def get(
        self, owner_id: str, connection_id: str, *, lock: bool = False
    ) -> McpConnection | None:
        stmt = select(McpConnection).where(
            McpConnection.owner_id == owner_id, McpConnection.id == connection_id
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def refresh(self, owner_id: str, connection_id: str) -> McpConnection | None:
        stmt = (
            select(McpConnection)
            .where(McpConnection.owner_id == owner_id, McpConnection.id == connection_id)
            .execution_options(populate_existing=True)
        )
        return await self.db.scalar(stmt)

    async def update_catalog_if_current(
        self,
        *,
        owner_id: str,
        connection_id: str,
        generation: int,
        catalog: list[dict],
        approved: list[str],
        now,
    ) -> bool:
        result = await self.db.execute(
            update(McpConnection)
            .where(
                McpConnection.owner_id == owner_id,
                McpConnection.id == connection_id,
                McpConnection.generation == generation,
                McpConnection.status != "revoked",
            )
            .values(
                catalog=catalog,
                approved=approved,
                discovered_at=now,
                last_checked_at=now,
                status="connected",
                error_code=None,
                generation=McpConnection.generation + 1,
            )
            .returning(McpConnection.id)
        )
        return result.scalar_one_or_none() is not None

    async def update_health_if_current(
        self,
        owner_id: str,
        connection_id: str,
        generation: int,
        *,
        status: str,
        error_code: str | None,
    ) -> bool:
        result = await self.db.execute(
            update(McpConnection)
            .where(
                McpConnection.owner_id == owner_id,
                McpConnection.id == connection_id,
                McpConnection.generation == generation,
                McpConnection.status != "revoked",
            )
            .values(status=status, error_code=error_code, last_checked_at=datetime.now(UTC))
            .returning(McpConnection.id)
        )
        return result.scalar_one_or_none() is not None

    async def activity(self, owner_id: str, integration_id: str) -> list[IntegrationAuditEvent]:
        return list(
            await self.db.scalars(
                select(IntegrationAuditEvent)
                .where(
                    IntegrationAuditEvent.tenant_id == owner_id,
                    IntegrationAuditEvent.integration_id == integration_id,
                )
                .order_by(IntegrationAuditEvent.created_at.desc())
                .limit(50)
            )
        )
