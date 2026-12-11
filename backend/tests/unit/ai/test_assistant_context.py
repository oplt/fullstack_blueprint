"""Organization-aware assistant scope resolution."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai.assistant_context import (
    READ_PERMISSION,
    WRITE_PERMISSION,
    AssistantExecutionScope,
    resolve_assistant_scope,
)
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.projects.errors import ProjectError, ProjectErrorCode
from backend.modules.projects.service import ProjectsService
from fastapi import HTTPException


def user(user_id: str = "user-1", is_admin: bool = False):
    return SimpleNamespace(id=user_id, is_admin=is_admin)


@pytest.mark.asyncio
async def test_personal_scope_keeps_the_user_tenant():
    scope = await resolve_assistant_scope(None, user())
    assert scope.tenant_id == "user-1"
    assert scope.organization_id is None
    assert scope.permissions == frozenset({READ_PERMISSION, WRITE_PERMISSION})


@pytest.mark.asyncio
async def test_organization_scope_is_separate_from_the_personal_tenant(monkeypatch):
    monkeypatch.setattr(
        OrganizationsRepository,
        "get_membership",
        AsyncMock(return_value=SimpleNamespace(role="member")),
    )
    scope = await resolve_assistant_scope(SimpleNamespace(), user(), organization_id="org-1")
    assert isinstance(scope, AssistantExecutionScope)
    assert scope.tenant_id == "user-1"
    assert scope.organization_id == "org-1"
    assert scope.project_id is None
    assert scope.permissions == frozenset({READ_PERMISSION})


@pytest.mark.asyncio
async def test_organization_write_capability_requires_owner_or_admin_role(monkeypatch):
    monkeypatch.setattr(
        OrganizationsRepository,
        "get_membership",
        AsyncMock(return_value=SimpleNamespace(role="admin")),
    )
    scope = await resolve_assistant_scope(SimpleNamespace(), user(), organization_id="org-1")
    assert WRITE_PERMISSION in scope.permissions


@pytest.mark.asyncio
async def test_organization_scope_requires_current_membership(monkeypatch):
    monkeypatch.setattr(
        OrganizationsRepository,
        "get_membership",
        AsyncMock(return_value=None),
    )
    with pytest.raises(HTTPException) as error:
        await resolve_assistant_scope(SimpleNamespace(), user(), organization_id="org-1")
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_selected_project_requires_current_access(monkeypatch):
    monkeypatch.setattr(
        ProjectsService,
        "get_project",
        AsyncMock(side_effect=ProjectError(ProjectErrorCode.PROJECT_NOT_FOUND)),
    )
    with pytest.raises(ProjectError):
        await resolve_assistant_scope(SimpleNamespace(), user(), project_id="revoked-project")


@pytest.mark.asyncio
async def test_projects_are_rejected_in_organization_scope(monkeypatch):
    monkeypatch.setattr(
        OrganizationsRepository,
        "get_membership",
        AsyncMock(return_value=SimpleNamespace(role="member")),
    )
    with pytest.raises(HTTPException) as error:
        await resolve_assistant_scope(
            SimpleNamespace(),
            user(),
            organization_id="org-1",
            project_id="personal-project",
        )
    assert error.value.status_code == 403


class _Scalars:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _DocumentDb:
    def __init__(self, rows):
        self.rows = rows

    async def scalars(self, _statement):
        return _Scalars(self.rows)


@pytest.mark.asyncio
async def test_document_ids_are_bound_to_selected_organization(monkeypatch):
    monkeypatch.setattr(
        OrganizationsRepository,
        "get_membership",
        AsyncMock(return_value=SimpleNamespace(role="member")),
    )
    scope = await resolve_assistant_scope(
        _DocumentDb(["doc-1"]),
        user(),
        organization_id="org-1",
        document_ids=("doc-1",),
    )
    assert scope.document_ids == ("doc-1",)

    with pytest.raises(HTTPException) as error:
        await resolve_assistant_scope(
            _DocumentDb(["doc-1"]),
            user(),
            organization_id="org-1",
            document_ids=("doc-2",),
        )
    assert error.value.status_code == 403
