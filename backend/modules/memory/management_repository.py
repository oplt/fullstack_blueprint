"""Registry-first owner management; membership filtering precedes count/limit."""

from datetime import UTC, datetime

from sqlalchemy import and_, exists, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.pagination import paginate_scalars
from backend.modules.memory.domain import EXPIRABLE_STATUSES
from backend.modules.memory.models import MemoryRegistry
from backend.modules.projects.models import ProjectMember


def owned_records(user_id: str):
    return select(MemoryRegistry).where(
        MemoryRegistry.user_id == user_id,
        or_(
            MemoryRegistry.project_id.is_(None),
            exists(
                select(1).where(
                    ProjectMember.project_id == MemoryRegistry.project_id,
                    ProjectMember.user_id == user_id,
                )
            ),
        ),
    )


class MemoryManagementRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def page(  # noqa: PLR0913 - explicit owner-management filters
        self,
        user_id: str,
        *,
        limit: int,
        offset: int = 0,
        memory_level=None,
        project_id=None,
        agent_id=None,
        run_id=None,
        status="active",
    ):
        stmt = owned_records(user_id)
        now = datetime.now(UTC)
        if status == "expired":
            stmt = stmt.where(
                or_(
                    MemoryRegistry.status == "expired",
                    and_(
                        MemoryRegistry.status.in_(EXPIRABLE_STATUSES),
                        or_(
                            MemoryRegistry.expires_at <= now,
                            and_(
                                MemoryRegistry.status == "pending_confirmation",
                                MemoryRegistry.review_expires_at <= now,
                            ),
                        ),
                    ),
                )
            )
        elif status:
            stmt = stmt.where(MemoryRegistry.status == status)
            if status in EXPIRABLE_STATUSES:
                stmt = stmt.where(
                    or_(MemoryRegistry.expires_at.is_(None), MemoryRegistry.expires_at > now)
                )
                if status == "pending_confirmation":
                    stmt = stmt.where(
                        or_(
                            MemoryRegistry.review_expires_at.is_(None),
                            MemoryRegistry.review_expires_at > now,
                        )
                    )
        for column, value in (
            (MemoryRegistry.memory_level, memory_level),
            (MemoryRegistry.project_id, project_id),
            (MemoryRegistry.agent_id, agent_id),
            (MemoryRegistry.run_id, run_id),
        ):
            if value is not None:
                stmt = stmt.where(column == value)
        return await paginate_scalars(
            self.db,
            stmt.order_by(MemoryRegistry.created_at.desc(), MemoryRegistry.id.desc()),
            limit=limit,
            offset=offset,
        )

    async def export_batch(self, user_id: str, cutoff: datetime, after=None, limit: int = 100):
        stmt = owned_records(user_id).where(MemoryRegistry.created_at <= cutoff)
        if after is not None:
            stmt = stmt.where(tuple_(MemoryRegistry.created_at, MemoryRegistry.id) < after)
        result = await self.db.execute(
            stmt.order_by(MemoryRegistry.created_at.desc(), MemoryRegistry.id.desc()).limit(limit)
        )
        return list(result.scalars().all())

    async def transition(
        self,
        row_id: str,
        user_id: str,
        expected_version: int,
        source: str,
        *,
        commit: bool = True,
        **values,
    ) -> bool:
        stmt = update(MemoryRegistry).where(
            MemoryRegistry.id == row_id,
            MemoryRegistry.user_id == user_id,
            MemoryRegistry.version == expected_version,
            MemoryRegistry.status == source,
        )
        if source == "pending_confirmation" and values.get("status") != "deleted":
            now = datetime.now(UTC)
            stmt = stmt.where(
                or_(MemoryRegistry.expires_at.is_(None), MemoryRegistry.expires_at > now),
                or_(
                    MemoryRegistry.review_expires_at.is_(None),
                    MemoryRegistry.review_expires_at > now,
                ),
            )
        result = await self.db.execute(
            stmt.values(**values)
            .returning(MemoryRegistry.id)
            .execution_options(synchronize_session=False)
        )
        changed = result.scalar_one_or_none() is not None
        if commit:
            await self.db.commit()
        return changed
