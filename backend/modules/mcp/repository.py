from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, and_, func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.capabilities.models import IntegrationAuditEvent, TenantIntegration
from backend.modules.mcp.models import McpConnection


@dataclass(frozen=True, slots=True)
class McpOwnerScope:
    """Resolved ownership of MCP connections and their credentials.

    ``tenant_id`` is the credential tenant: the personal user id or the
    organization id. ``actor_id`` is the authenticated principal acting on the
    scope and is never inferred from model arguments. A bare string is accepted
    in legacy call sites and always means a personal owner user id; production
    code must pass a resolved scope.
    """

    kind: str  # "personal" | "organization"
    tenant_id: str
    actor_id: str | None = None
    organization_id: str | None = None

    @classmethod
    def personal(cls, user_id: str, *, actor_id: str | None = None) -> McpOwnerScope:
        return cls(kind="personal", tenant_id=user_id, actor_id=actor_id or user_id)

    @classmethod
    def organization(cls, organization_id: str, *, actor_id: str) -> McpOwnerScope:
        return cls(
            kind="organization",
            tenant_id=organization_id,
            actor_id=actor_id,
            organization_id=organization_id,
        )

    @classmethod
    def coerce(cls, owner: McpOwnerScope | str) -> McpOwnerScope:
        if isinstance(owner, McpOwnerScope):
            return owner
        return cls.personal(owner)


def owner_clauses(scope: McpOwnerScope) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    """Owner scope predicates for connection selectors."""
    if scope.organization_id is not None:
        return (
            McpConnection.owner_id.is_(None),
            McpConnection.organization_id == scope.organization_id,
        )
    return (
        McpConnection.owner_id == scope.tenant_id,
        McpConnection.organization_id.is_(None),
    )


def _credential_tenant_clauses(
    scope: McpOwnerScope,
) -> tuple[ColumnElement[bool], ColumnElement[bool] | None]:
    """Credential tenant match; personal credentials additionally require the
    installing user to be the owner, so one user's credentials never surface in
    another user's personal scope."""
    tenant = TenantIntegration.tenant_id == scope.tenant_id
    if scope.organization_id is not None:
        return tenant, None
    return tenant, TenantIntegration.installed_by_user_id == scope.tenant_id


class McpRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _active_credential_clauses(scope: McpOwnerScope) -> list[ColumnElement[bool]]:
        tenant, installer = _credential_tenant_clauses(scope)
        clauses = [
            TenantIntegration.id == McpConnection.integration_id,
            tenant,
            TenantIntegration.provider_account_id == McpConnection.provider_account_id,
            TenantIntegration.status == "active",
            TenantIntegration.encrypted_credentials.is_not(None),
            TenantIntegration.encrypted_credentials != "",
        ]
        if installer is not None:
            clauses.append(installer)
        return clauses

    async def granted_scopes(
        self, owner: McpOwnerScope | str, connection_id: str
    ) -> list[str] | None:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        return await self.db.scalar(
            select(TenantIntegration.granted_scopes_json)
            .select_from(McpConnection)
            .join(TenantIntegration, and_(*self._active_credential_clauses(scope)))
            .where(owner_id, organization_id, McpConnection.id == connection_id)
        )

    async def list(
        self, owner: McpOwnerScope | str, *, preferred: Collection[str] = ()
    ) -> list[McpConnection]:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        return list(
            await self.db.scalars(
                select(McpConnection)
                .where(owner_id, organization_id)
                .order_by(
                    (McpConnection.status == "revoked"),
                    McpConnection.server_name.in_(preferred).desc(),
                    McpConnection.created_at,
                    McpConnection.id,
                )
                .limit(32)
            )
        )

    async def list_with_scopes(
        self, owner: McpOwnerScope | str, *, preferred: Collection[str] = ()
    ) -> list[tuple[McpConnection, list[str] | None]]:
        """Return connections joined with their active integration's granted scopes.

        Revoked or stale connections have no active integration and receive None,
        which means none of their tools is eligible, even without required scopes.
        """
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        join = self._active_credential_clauses(scope)
        stmt = (
            select(McpConnection, TenantIntegration.granted_scopes_json)
            .outerjoin(
                TenantIntegration,
                and_(*join),
            )
            .where(owner_id, organization_id)
            .order_by(
                (McpConnection.status == "revoked"),
                McpConnection.server_name.in_(preferred).desc(),
                McpConnection.created_at,
                McpConnection.id,
            )
            .limit(32)
        )
        result = await self.db.execute(stmt)
        return [(connection, scopes) for connection, scopes in result.all()]

    async def page(
        self, owner: McpOwnerScope | str, *, archived: bool, cursor: str | None, limit: int
    ) -> list[McpConnection] | None:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        stmt = select(McpConnection).where(
            owner_id, organization_id, (McpConnection.status == "revoked") == archived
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

    async def page_with_scopes(
        self,
        owner: McpOwnerScope | str,
        *,
        archived: bool,
        cursor: str | None,
        limit: int,
    ) -> list[tuple[McpConnection, list[str] | None]] | None:
        """Paged connections joined with active integration granted scopes."""
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        join = self._active_credential_clauses(scope)
        base = (
            select(McpConnection, TenantIntegration.granted_scopes_json)
            .outerjoin(
                TenantIntegration,
                and_(*join),
            )
            .where(
                owner_id,
                organization_id,
                (McpConnection.status == "revoked") == archived,
            )
        )
        if cursor:
            anchor = (
                await self.db.execute(
                    select(McpConnection.created_at, McpConnection.id).where(
                        owner_id, organization_id, McpConnection.id == cursor
                    )
                )
            ).first()
            if anchor is None:
                return None
            base = base.where(tuple_(McpConnection.created_at, McpConnection.id) < anchor)
        result = await self.db.execute(
            base.order_by(McpConnection.created_at.desc(), McpConnection.id.desc()).limit(limit)
        )
        return [(connection, scopes) for connection, scopes in result.all()]

    async def connected(
        self, owner: McpOwnerScope | str, server_names: Collection[str]
    ) -> list[tuple[McpConnection, list[str]]]:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        join = self._active_credential_clauses(scope)
        result = await self.db.execute(
            select(McpConnection, TenantIntegration.granted_scopes_json)
            .join(TenantIntegration, and_(*join))
            .where(
                owner_id,
                organization_id,
                McpConnection.status == "connected",
                McpConnection.server_name.in_(server_names),
            )
            .order_by(McpConnection.server_name, McpConnection.id)
        )
        return [(connection, scopes) for connection, scopes in result]

    async def count_active(self, owner: McpOwnerScope | str) -> int:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        return (
            await self.db.scalar(
                select(func.count())
                .select_from(McpConnection)
                .where(owner_id, organization_id, McpConnection.status != "revoked")
            )
            or 0
        )

    async def count_active_for_server(self, owner: McpOwnerScope | str, server_name: str) -> int:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        return (
            await self.db.scalar(
                select(func.count())
                .select_from(McpConnection)
                .where(
                    owner_id,
                    organization_id,
                    McpConnection.server_name == server_name,
                    McpConnection.status != "revoked",
                )
            )
            or 0
        )

    async def get(
        self, owner: McpOwnerScope | str, connection_id: str, *, lock: bool = False
    ) -> McpConnection | None:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        stmt = select(McpConnection).where(
            owner_id, organization_id, McpConnection.id == connection_id
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def get_by_server(
        self, owner: McpOwnerScope | str, server_name: str
    ) -> McpConnection | None:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        result = await self.db.scalars(
            select(McpConnection)
            .where(owner_id, organization_id, McpConnection.server_name == server_name)
            .order_by(McpConnection.id)
            .limit(2)
            .execution_options(populate_existing=True)
        )
        rows = list(result.all())
        if len(rows) > 1:
            from fastapi import HTTPException  # noqa: PLC0415

            raise HTTPException(409, "Select an explicit reconnect target")
        return rows[0] if rows else None

    async def refresh(self, owner: McpOwnerScope | str, connection_id: str) -> McpConnection | None:
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        stmt = (
            select(McpConnection)
            .where(owner_id, organization_id, McpConnection.id == connection_id)
            .execution_options(populate_existing=True)
        )
        return await self.db.scalar(stmt)

    def _current_health(self, scope: McpOwnerScope, connection_id: str, generation: int):
        owner_id, organization_id = owner_clauses(scope)
        return update(McpConnection).where(
            owner_id,
            organization_id,
            McpConnection.id == connection_id,
            McpConnection.generation == generation,
            McpConnection.status != "revoked",
        )

    async def reserve_health_attempt(
        self, owner: McpOwnerScope | str, connection_id: str, generation: int
    ) -> int | None:
        return await self.db.scalar(
            self._current_health(McpOwnerScope.coerce(owner), connection_id, generation)
            .values(health_attempt=McpConnection.health_attempt + 1)
            .returning(McpConnection.health_attempt)
        )

    async def update_catalog_if_current(  # noqa: PLR0913
        self,
        *,
        owner: McpOwnerScope | str,
        connection_id: str,
        generation: int,
        attempt: int | None,
        changed: bool,
        catalog: list[dict],
        approved: list[str],
        now,
    ) -> bool:
        result = await self.db.execute(
            self._current_health(McpOwnerScope.coerce(owner), connection_id, generation)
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
        owner: McpOwnerScope | str,
        connection_id: str,
        generation: int,
        attempt: int,
        *,
        status: str,
        error_code: str | None,
    ) -> bool:
        result = await self.db.execute(
            self._current_health(McpOwnerScope.coerce(owner), connection_id, generation)
            .where(McpConnection.health_attempt == attempt)
            .values(status=status, error_code=error_code, last_checked_at=datetime.now(UTC))
            .returning(McpConnection.id)
        )
        return result.scalar_one_or_none() is not None

    async def invalidate_failure_if_current(  # noqa: PLR0913 - CAS fields are explicit
        self,
        *,
        owner: McpOwnerScope | str,
        connection_id: str,
        generation: int,
        attempt: int | None,
        server_fingerprint: str,
        error_code: str,
        invalidate_tool_ids: list[str] | None = None,
        increment_generation: bool = False,
    ) -> bool:
        """CAS a health/test/fresh-catalog failure without mutating newer state."""
        scope = McpOwnerScope.coerce(owner)
        owner_id, organization_id = owner_clauses(scope)
        stmt = select(McpConnection).where(
            owner_id,
            organization_id,
            McpConnection.id == connection_id,
            McpConnection.generation == generation,
            McpConnection.endpoint_hash == server_fingerprint,
            McpConnection.status != "revoked",
        )
        if attempt is not None:
            stmt = stmt.where(McpConnection.health_attempt == attempt)
        row = await self.db.scalar(stmt.with_for_update())
        if row is None:
            return False
        row.status = "unhealthy"
        row.error_code = error_code
        row.last_checked_at = datetime.now(UTC)
        if invalidate_tool_ids:
            invalidated = set(invalidate_tool_ids)
            row.approved = [
                identifier for identifier in row.approved if identifier not in invalidated
            ]
        elif invalidate_tool_ids == []:
            row.approved = []
        if increment_generation:
            row.generation += 1
        await self.db.flush()
        return True

    async def activity_page(
        self, owner: McpOwnerScope | str, integration_id: str, *, cursor: str | None, limit: int
    ) -> list[IntegrationAuditEvent] | None:
        scope = McpOwnerScope.coerce(owner)
        stmt = select(IntegrationAuditEvent).where(
            IntegrationAuditEvent.tenant_id == scope.tenant_id,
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

    async def activity(
        self, owner: McpOwnerScope | str, integration_id: str
    ) -> list[IntegrationAuditEvent]:
        return await self.activity_page(owner, integration_id, cursor=None, limit=50) or []
