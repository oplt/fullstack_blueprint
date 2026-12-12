"""Identity data exposed to other business modules.

Lookups participate in the caller's session and never commit it. ORM rows stay
inside identity; callers receive only the fields needed for display and audit.
"""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.identity.models import User
from backend.modules.identity.repository import IdentityRepository, UsersRepository

__all__ = ["UserSummary", "get_active_user", "get_user", "user_summary"]


@dataclass(frozen=True, slots=True)
class UserSummary:
    id: str
    email: str
    full_name: str | None


def user_summary(user: User) -> UserSummary:
    return UserSummary(id=user.id, email=user.email, full_name=user.full_name)


async def get_active_user(db: AsyncSession, user_id: str) -> UserSummary | None:
    user = await UsersRepository(db).get_active_user_by_id(user_id)
    return user_summary(user) if user is not None else None


async def get_user(db: AsyncSession, user_id: str) -> UserSummary | None:
    """Resolve an existing user without imposing an active-user policy."""
    user = await IdentityRepository(db).get_user_by_id(user_id)
    return user_summary(user) if user is not None else None
