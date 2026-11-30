"""Queue admission locks follow owner -> installation -> link ordering."""

from datetime import timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.identity.models import User

from .models import MessagingInstallation, MessagingJob, MessagingLink, now


async def lock_link(db: AsyncSession, link: MessagingLink) -> MessagingLink:
    await db.execute(
        select(User)
        .where(User.id == link.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if link.installation_id:
        await db.execute(
            select(MessagingInstallation)
            .where(MessagingInstallation.id == link.installation_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    else:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": f"messaging:{link.provider}:legacy"},
        )
    return (
        await db.scalars(
            select(MessagingLink)
            .where(MessagingLink.id == link.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()


async def installation_has_capacity(db: AsyncSession, link: MessagingLink) -> bool:
    count = await db.scalar(
        select(func.count())
        .select_from(MessagingJob)
        .where(
            MessagingJob.installation_id == link.installation_id,
            MessagingJob.provider == link.provider,
            MessagingJob.created_at >= now() - timedelta(minutes=1),
        )
    )
    return (count or 0) < settings.MESSAGING_PER_INSTALLATION_RATE_LIMIT


async def link_counts(db: AsyncSession, link_id: str) -> tuple[int, int]:
    recent = MessagingJob.created_at >= now() - timedelta(minutes=1)
    pending = MessagingJob.status.in_(("pending", "generating", "ready_to_send", "sending"))
    row = (
        await db.execute(
            select(
                func.count().filter(MessagingJob.direction == "inbound", recent),
                func.count().filter(pending),
            ).where(MessagingJob.link_id == link_id, recent | pending)
        )
    ).one()
    return int(row[0]), int(row[1])
