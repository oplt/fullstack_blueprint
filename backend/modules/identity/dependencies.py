import logging
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Cookie, Depends, Header, HTTPException, WebSocket
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.db.dependencies import get_db
from backend.core.processing_policy import use_policy
from backend.core.security import decode_token
from backend.modules.identity.models import User
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.identity.public import Principal, principal_from_user
from backend.modules.identity.repository import IdentityRepository

logger = logging.getLogger("backend.authz")


async def _get_authenticated_user(access_token: str | None, db: AsyncSession) -> User:
    try:
        if not access_token:
            raise HTTPException(status_code=401, detail="Authentication required")
        payload = decode_token(access_token)
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user_id = payload.get("sub")
        session_id = payload.get("sid")
        if not isinstance(user_id, str) or not user_id:
            raise HTTPException(status_code=401, detail="Invalid token subject")
        if not isinstance(session_id, str) or not session_id:
            raise HTTPException(status_code=401, detail="Invalid token session")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid token") from exc

    repo = IdentityRepository(db)
    user = await repo.get_user_for_active_session(user_id, session_id)
    if not user:
        raise HTTPException(status_code=401, detail="Session is no longer valid")

    return user


async def get_current_user(
    access_token: str | None = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> User:
    user = await _get_authenticated_user(access_token, db)
    if settings.REQUIRE_EMAIL_VERIFICATION and not user.is_verified:
        raise HTTPException(status_code=403, detail="Verify your email before accessing the app")
    return user


async def get_authenticated_user(
    access_token: str | None = Cookie(default=None, alias=settings.ACCESS_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> User:
    return await _get_authenticated_user(access_token, db)


async def get_websocket_user(
    websocket: WebSocket,
    db: AsyncSession = Depends(get_db),
) -> User:
    """Authenticate a WebSocket using the same access cookie as HTTP routes."""
    token = websocket.cookies.get(settings.ACCESS_COOKIE_NAME)
    user = await _get_authenticated_user(token, db)
    if settings.REQUIRE_EMAIL_VERIFICATION and not user.is_verified:
        raise HTTPException(status_code=403, detail="Verify your email before accessing the app")
    return user


async def get_authorized_organization_id(
    organization_id: Annotated[str | None, Header(alias="X-Organization-Id")] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> AsyncIterator[str | None]:
    """Resolve an optional active organization after membership validation.

    The client may select a tenant context, but the selection is only trusted
    after confirming that the current user is a member.
    """

    if organization_id is None:
        yield None
        return
    membership = await OrganizationsRepository(db).get_membership(organization_id, current_user.id)
    if membership is None:
        logger.warning(
            "organization_access_denied",
            extra={"event": "organization_access_denied", "outcome": "rejected"},
        )
        raise HTTPException(status_code=403, detail="Organization access denied")
    policy = await resolve_for_organization(db, organization_id)
    with use_policy(policy):
        yield organization_id


async def get_current_principal(user: User = Depends(get_current_user)) -> Principal:
    return principal_from_user(user)


async def get_websocket_principal(user: User = Depends(get_websocket_user)) -> Principal:
    return principal_from_user(user)
