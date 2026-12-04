from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.capabilities.models import IntegrationAuditEvent, TenantIntegration
from backend.modules.mcp.models import McpConnection


class McpRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list(self, owner_id: str, *, preferred: Collection[str] = ()) -> list[McpConnection]:
        return list(
            await self.db.scalars(
                select(McpConnection)
                .where(McpConnection.owner_id == owner_id)
                .order_by(
                    (McpConnection.status == "revoked"),
                    McpConnection.server_name.in_(preferred).desc(),
                    McpConnection.created_at,
                    McpConnection.id,
                )
                .limit(32)
            )
        )

    async def page(
        self, owner_id: str, *, archived: bool, cursor: str | None, limit: int
    ) -> list[McpConnection] | None:
        stmt = select(McpConnection).where(
            McpConnection.owner_id == owner_id, (McpConnection.status == "revoked") == archived
        )
        if cursor:
            row = await self.db.scalar(stmt.where(McpConnection.id == cursor))
            if row is None:
                return None
            stmt = stmt.where(
                tuple_(McpConnection.created_at, McpConnection.id) < (row.created_at, row.id)
            )
        return list(
            await self.db.scalars(
                stmt.order_by(McpConnection.created_at.desc(), McpConnection.id.desc()).limit(limit)
            )
        )

    async def connected(
        self, owner_id: str, server_names: Collection[str]
    ) -> list[tuple[McpConnection, list[str]]]:
        result = await self.db.execute(
            select(McpConnection, TenantIntegration.granted_scopes_json)
            .join(TenantIntegration, TenantIntegration.id == McpConnection.integration_id)
            .where(
                McpConnection.owner_id == owner_id,
                McpConnection.status == "connected",
                McpConnection.server_name.in_(server_names),
                TenantIntegration.tenant_id == owner_id,
                TenantIntegration.installed_by_user_id == owner_id,
                TenantIntegration.status == "active",
            )
            .order_by(McpConnection.server_name, McpConnection.id)
        )
        return [(connection, scopes) for connection, scopes in result]

    async def count_active(self, owner_id: str) -> int:
        return (
            await self.db.scalar(
                select(func.count())
                .select_from(McpConnection)
                .where(McpConnection.owner_id == owner_id, McpConnection.status != "revoked")
            )
            or 0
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

    async def get_by_server(self, owner_id: str, server_name: str) -> McpConnection | None:
        return await self.db.scalar(
            select(McpConnection)
            .where(McpConnection.owner_id == owner_id, McpConnection.server_name == server_name)
            .execution_options(populate_existing=True)
        )

    async def refresh(self, owner_id: str, connection_id: str) -> McpConnection | None:
        stmt = (
            select(McpConnection)
            .where(McpConnection.owner_id == owner_id, McpConnection.id == connection_id)
            .execution_options(populate_existing=True)
        )
        return await self.db.scalar(stmt)

    def _current_health(self, owner_id: str, connection_id: str, generation: int):
        return update(McpConnection).where(
            McpConnection.owner_id == owner_id,
            McpConnection.id == connection_id,
            McpConnection.generation == generation,
            McpConnection.status != "revoked",
        )

    async def reserve_health_attempt(
        self, owner_id: str, connection_id: str, generation: int
    ) -> int | None:
        return await self.db.scalar(
            self._current_health(owner_id, connection_id, generation)
            .values(health_attempt=McpConnection.health_attempt + 1)
            .returning(McpConnection.health_attempt)
        )

    async def update_catalog_if_current(  # noqa: PLR0913
        self,
        *,
        owner_id: str,
        connection_id: str,
        generation: int,
        attempt: int,
        changed: bool,
        catalog: list[dict],
        approved: list[str],
        now,
    ) -> bool:
        result = await self.db.execute(
            self._current_health(owner_id, connection_id, generation)
            .where(McpConnection.health_attempt == attempt)
            .values(
                catalog=catalog,
                approved=approved,
                discovered_at=now,
                last_checked_at=now,
                status="connected",
                error_code=None,
                generation=McpConnection.generation + int(changed),
            )
            .returning(McpConnection.id)
        )
        return result.scalar_one_or_none() is not None

    async def update_health_if_current(
        self,
        owner_id: str,
        connection_id: str,
        generation: int,
        attempt: int,
        *,
        status: str,
        error_code: str | None,
    ) -> bool:
        result = await self.db.execute(
            self._current_health(owner_id, connection_id, generation)
            .where(McpConnection.health_attempt == attempt)
            .values(status=status, error_code=error_code, last_checked_at=datetime.now(UTC))
            .returning(McpConnection.id)
        )
        return result.scalar_one_or_none() is not None

    async def activity_page(
        self, owner_id: str, integration_id: str, *, cursor: str | None, limit: int
    ) -> list[IntegrationAuditEvent] | None:
        stmt = select(IntegrationAuditEvent).where(
            IntegrationAuditEvent.tenant_id == owner_id,
            IntegrationAuditEvent.integration_id == integration_id,
        )
        if cursor:
            row = await self.db.scalar(stmt.where(IntegrationAuditEvent.id == cursor))
            if row is None:
                return None
            stmt = stmt.where(
                tuple_(IntegrationAuditEvent.created_at, IntegrationAuditEvent.id)
                < (row.created_at, row.id)
            )
        return list(
            await self.db.scalars(
                stmt.order_by(
                    IntegrationAuditEvent.created_at.desc(), IntegrationAuditEvent.id.desc()
                ).limit(limit)
            )
        )

    async def activity(self, owner_id: str, integration_id: str) -> list[IntegrationAuditEvent]:
        return await self.activity_page(owner_id, integration_id, cursor=None, limit=50) or []
