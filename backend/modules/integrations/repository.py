from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.pagination import DEFAULT_PAGE_LIMIT, paginate_scalars
from backend.modules.integrations.models import ApiKey, WebhookEndpoint


class IntegrationRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_api_keys_for_user(self, user_id: str, *, limit: int, offset: int):
        stmt = select(ApiKey).where(ApiKey.user_id == user_id).order_by(ApiKey.created_at.desc())
        return await paginate_scalars(
            self.db, stmt, limit=limit or DEFAULT_PAGE_LIMIT, offset=offset
        )

    async def get_api_key_for_user(
        self, user_id: str, api_key_id: str, *, lock: bool = False
    ) -> ApiKey | None:
        stmt = select(ApiKey).where(ApiKey.user_id == user_id, ApiKey.id == api_key_id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return await self.db.scalar(stmt)

    async def create_api_key(self, **kwargs) -> ApiKey:
        row = ApiKey(**kwargs)
        self.db.add(row)
        await self.db.flush()
        return row

    async def list_webhooks_for_user(self, user_id: str, *, limit: int, offset: int):
        stmt = (
            select(WebhookEndpoint)
            .where(WebhookEndpoint.user_id == user_id)
            .order_by(WebhookEndpoint.created_at.desc())
        )
        return await paginate_scalars(
            self.db, stmt, limit=limit or DEFAULT_PAGE_LIMIT, offset=offset
        )

    async def get_webhook_for_user(self, user_id: str, webhook_id: str) -> WebhookEndpoint | None:
        return await self.db.scalar(
            select(WebhookEndpoint).where(
                WebhookEndpoint.user_id == user_id, WebhookEndpoint.id == webhook_id
            )
        )

    async def create_webhook(self, **kwargs) -> WebhookEndpoint:
        row = WebhookEndpoint(**kwargs)
        self.db.add(row)
        await self.db.flush()
        return row

    async def delete_webhook(self, webhook: WebhookEndpoint) -> None:
        await self.db.delete(webhook)
        await self.db.flush()
