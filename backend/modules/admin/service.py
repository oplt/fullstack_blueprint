"""Admin application use cases; routers only map requests and responses."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import AuditRepository
from backend.modules.events.domain import DomainEvent
from backend.modules.events.public import record_event
from backend.modules.identity.public import (
    AccountSummary,
    account_counts,
    get_account,
    list_accounts,
    set_account_active,
)
from backend.modules.notifications.public import count_notifications


class AdminService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.audit_repository = AuditRepository(db)

    async def list_users(
        self,
        *,
        page: int,
        page_size: int,
        search: str | None,
    ) -> tuple[list[AccountSummary], int]:
        return await list_accounts(self.db, page=page, page_size=page_size, search=search)

    async def get_user(self, user_id: str) -> AccountSummary | None:
        return await get_account(self.db, user_id)

    async def update_user_status(
        self,
        *,
        user_id: str,
        admin_id: str,
        is_active: bool,
    ) -> AccountSummary | None:
        user = await set_account_active(self.db, user_id, is_active=is_active)
        if user is None:
            return None
        await self.audit_repository.log(
            action="admin.update_user_status",
            user_id=admin_id,
            resource_type="user",
            resource_id=user.id,
            metadata={"is_active": is_active},
        )
        await record_event(
            self.db,
            DomainEvent(
                event_type="admin.user_status_changed.v1",
                aggregate_type="user",
                aggregate_id=user.id,
                producer="admin",
                payload={"is_active": is_active, "actor_user_id": admin_id},
            ),
        )
        await self.db.commit()
        return user

    async def list_audit_logs(self):
        return await self.audit_repository.list_recent(limit=100)

    async def metrics(self) -> tuple[int, int, int, int]:
        total, verified, active = await account_counts(self.db)
        return total, verified, active, await count_notifications(self.db)
