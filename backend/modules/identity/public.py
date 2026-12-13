"""Identity data exposed to other business modules.

Lookups participate in the caller's session and never commit it. ORM rows stay
inside identity; callers receive only the fields needed for display and audit.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.identity.models import User
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.identity.repository import IdentityRepository, UsersRepository

__all__ = [
    "AccountSummary",
    "Principal",
    "UserSummary",
    "account_counts",
    "get_account",
    "get_active_user",
    "get_principal",
    "get_user",
    "list_accounts",
    "organization_role",
    "principal_from_user",
    "set_account_active",
    "user_summary",
]


@dataclass(frozen=True, slots=True)
class UserSummary:
    id: str
    email: str
    full_name: str | None


def user_summary(user: User | UserSummary) -> UserSummary:
    return UserSummary(id=user.id, email=user.email, full_name=user.full_name)


async def get_active_user(db: AsyncSession, user_id: str) -> UserSummary | None:
    user = await UsersRepository(db).get_active_user_by_id(user_id)
    return user_summary(user) if user is not None else None


async def get_user(db: AsyncSession, user_id: str) -> UserSummary | None:
    """Resolve an existing user without imposing an active-user policy."""
    user = await IdentityRepository(db).get_user_by_id(user_id)
    return user_summary(user) if user is not None else None


@dataclass(frozen=True, slots=True)
class Principal(UserSummary):
    is_active: bool
    is_verified: bool
    is_admin: bool


def principal_from_user(user: User) -> Principal:
    return Principal(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        is_verified=user.is_verified,
        is_admin=user.is_admin,
    )


async def get_principal(
    db: AsyncSession, user_id: str, *, refresh: bool = False, for_update: bool = False
) -> Principal | None:
    """Read an account, optionally refreshing eligibility under the caller's row lock."""
    statement = select(User).where(User.id == user_id)
    if for_update:
        statement = statement.with_for_update()
    if refresh:
        statement = statement.execution_options(populate_existing=True)
    user = await db.scalar(statement)
    return principal_from_user(user) if user is not None else None


async def organization_role(db: AsyncSession, organization_id: str, user_id: str) -> str | None:
    member = await OrganizationsRepository(db).get_membership(organization_id, user_id)
    return member.role if member is not None else None


@dataclass(frozen=True, slots=True)
class AccountSummary(Principal):
    mfa_enabled: bool
    created_at: datetime


def _account_summary(user: User) -> AccountSummary:
    return AccountSummary(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        is_verified=user.is_verified,
        is_admin=user.is_admin,
        mfa_enabled=user.mfa_enabled,
        created_at=user.created_at,
    )


async def get_account(db: AsyncSession, user_id: str) -> AccountSummary | None:
    user = await IdentityRepository(db).get_user_by_id(user_id)
    return _account_summary(user) if user is not None else None


async def list_accounts(
    db: AsyncSession, *, page: int, page_size: int, search: str | None
) -> tuple[list[AccountSummary], int]:
    filters = []
    if search:
        search_term = f"%{search.strip()}%"
        filters.append(or_(User.email.ilike(search_term), User.full_name.ilike(search_term)))
    total_query = select(func.count()).select_from(User)
    data_query = select(User).order_by(User.created_at.desc())
    if filters:
        total_query = total_query.where(*filters)
        data_query = data_query.where(*filters)
    total = int(await db.scalar(total_query) or 0)
    result = await db.execute(data_query.offset((page - 1) * page_size).limit(page_size))
    return [_account_summary(user) for user in result.scalars().all()], total


async def set_account_active(
    db: AsyncSession, user_id: str, *, is_active: bool
) -> AccountSummary | None:
    """Change account status inside the administrator's audit transaction."""
    user = await IdentityRepository(db).get_user_by_id(user_id)
    if user is None:
        return None
    user.is_active = is_active
    if not is_active:
        await IdentityRepository(db).revoke_all_refresh_sessions_for_user(user_id)
    return _account_summary(user)


async def account_counts(db: AsyncSession) -> tuple[int, int, int]:
    result = await db.execute(
        select(
            func.count(),
            func.count().filter(User.is_verified.is_(True)),
            func.count().filter(User.is_active.is_(True)),
        ).select_from(User)
    )
    total, verified, active = result.one()
    return int(total or 0), int(verified or 0), int(active or 0)
