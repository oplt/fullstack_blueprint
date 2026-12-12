from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import ProcessingPolicy, current_policy
from backend.modules.identity import dependencies
from backend.modules.identity.models import User
from backend.modules.identity.organizations.repository import OrganizationsRepository
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = [pytest.mark.security, pytest.mark.tenant_isolation]


def _user() -> User:
    return cast(User, SimpleNamespace(id="user-1"))


@pytest.mark.asyncio
async def test_organization_header_is_optional() -> None:
    scope = dependencies.get_authorized_organization_id(
        None, cast(AsyncSession, AsyncMock()), _user()
    )
    assert await anext(scope) is None
    await scope.aclose()


@pytest.mark.asyncio
async def test_non_member_organization_is_rejected(monkeypatch) -> None:
    monkeypatch.setattr(OrganizationsRepository, "get_membership", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as error:
        await anext(
            dependencies.get_authorized_organization_id(
                "org-1", cast(AsyncSession, AsyncMock()), _user()
            )
        )
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_member_organization_is_returned(monkeypatch) -> None:
    monkeypatch.setattr(OrganizationsRepository, "get_membership", AsyncMock(return_value=object()))
    monkeypatch.setattr(
        dependencies,
        "resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.LOCAL_ONLY),
    )
    scope = dependencies.get_authorized_organization_id(
        "org-1", cast(AsyncSession, AsyncMock()), _user()
    )
    assert await anext(scope) == "org-1"
    assert current_policy() is ProcessingPolicy.LOCAL_ONLY
    await scope.aclose()
