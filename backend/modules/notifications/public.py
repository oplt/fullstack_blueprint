"""Notification write interface for commands owned by another module.

The caller supplies the session and owns commit/rollback. This preserves the
existing in-app row behavior while hiding notification persistence details.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.notifications.models import Notification
from backend.modules.notifications.repository import NotificationsRepository

__all__ = ["count_notifications", "record_in_app_notification"]


async def record_in_app_notification(
    db: AsyncSession,
    *,
    user_id: str,
    notification_type: str,
    title: str,
    body: str,
) -> None:
    await NotificationsRepository(db).create(
        user_id=user_id, type=notification_type, title=title, body=body
    )


async def count_notifications(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(Notification)) or 0)
