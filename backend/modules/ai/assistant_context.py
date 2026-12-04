"""Authoritative execution scope for interactive assistant runs.

Personal workspaces keep ``tenant_id`` equal to the user id. An organization
selection is carried separately and must be revalidated against current
membership. This avoids conflating organization membership with the personal
tenant used by conversations, checkpoints and approvals.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.identity.models import User
from backend.modules.identity.organizations.repository import OrganizationsRepository
from backend.modules.projects.service import ProjectsService
from backend.modules.rag.models import RagDocument

READ_PERMISSION = "ai.tool.read"
WRITE_PERMISSION = "ai.tool.write"


def assistant_permissions(_user: User) -> frozenset[str]:
    """Capabilities the authenticated user may propose through the assistant.

    Domain services still enforce ownership, roles and organization access; the
    registry enforces required permissions and approval requirements per tool.
    """

    return frozenset({READ_PERMISSION, WRITE_PERMISSION})


@dataclass(frozen=True, slots=True)
class AssistantExecutionScope:
    user_id: str
    tenant_id: str
    organization_id: str | None
    permissions: frozenset[str]
    project_id: str | None = None
    document_ids: tuple[str, ...] | None = None
    restricted_external_context: bool = False

    @classmethod
    def personal(cls, user: User) -> AssistantExecutionScope:
        return cls(
            user_id=user.id,
            tenant_id=user.id,
            organization_id=None,
            permissions=assistant_permissions(user),
        )


async def resolve_assistant_scope(
    db: AsyncSession,
    user: User,
    *,
    organization_id: str | None = None,
    project_id: str | None = None,
    document_ids: tuple[str, ...] | None = None,
) -> AssistantExecutionScope:
    """Revalidate organization membership before trusting a requested scope."""

    permissions = assistant_permissions(user)
    if organization_id:
        membership = await OrganizationsRepository(db).get_membership(organization_id, user.id)
        if membership is None:
            raise HTTPException(status_code=403, detail="Organization access denied")
        if membership.role not in {"owner", "admin"}:
            permissions = frozenset({READ_PERMISSION})
    if project_id:
        if organization_id:
            raise HTTPException(
                status_code=403,
                detail="Projects are personal-only and cannot be selected in organization scope",
            )
        await ProjectsService(db).get_project(user.id, project_id)
    if document_ids:
        requested = set(document_ids)
        statement = select(RagDocument.id).where(
            RagDocument.id.in_(requested),
            RagDocument.user_id == user.id,
            RagDocument.deleted_at.is_(None),
        )
        statement = statement.where(
            RagDocument.organization_id == organization_id
            if organization_id
            else RagDocument.organization_id.is_(None)
        )
        allowed = set((await db.scalars(statement)).all())
        if allowed != requested:
            raise HTTPException(status_code=403, detail="Document access denied")
    return AssistantExecutionScope(
        user_id=user.id,
        tenant_id=user.id,
        organization_id=organization_id,
        permissions=permissions,
        project_id=project_id,
        document_ids=document_ids,
    )
