from backend.modules.admin.settings.models import AppSetting
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession


class SettingsRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_all(self) -> list[AppSetting]:
        result = await self.db.scalars(select(AppSetting).order_by(AppSetting.key.asc()))
        return list(result.all())

    async def get_by_id(self, setting_id: str) -> AppSetting | None:
        return await self.db.scalar(select(AppSetting).where(AppSetting.id == setting_id))

    async def get_by_key(self, key: str) -> AppSetting | None:
        return await self.db.scalar(select(AppSetting).where(AppSetting.key == key))

    async def create(self, key: str, value: str, description: str | None) -> AppSetting:
        row = AppSetting(key=key, value=value, description=description)
        self.db.add(row)
        await self.db.flush()
        return row

    async def delete(self, setting: AppSetting) -> None:
        await self.db.delete(setting)
        await self.db.flush()

    async def upsert_defaults(self, rows: list[dict[str, str]]) -> int:
        if not rows:
            return 0
        result = await self.db.execute(
            insert(AppSetting).values(rows).on_conflict_do_nothing(index_elements=["key"])
        )
        return int(getattr(result, "rowcount", 0) or 0)
