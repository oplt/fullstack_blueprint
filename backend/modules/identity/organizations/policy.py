"""Trusted organization confidentiality setting for request and worker paths."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.processing_policy import PolicyViolation, ProcessingPolicy, resolve_policy
from backend.modules.identity.organizations.models import Organization


async def get_organization(db: AsyncSession, organization_id: str) -> Organization | None:
    return await db.scalar(select(Organization).where(Organization.id == organization_id))


async def resolve_for_organization(
    db: AsyncSession, organization_id: str | None
) -> ProcessingPolicy:
    if organization_id is None:
        return resolve_policy()
    organization = await get_organization(db, organization_id)
    if organization is None:
        raise PolicyViolation("organization processing", ProcessingPolicy.LOCAL_ONLY)
    return resolve_policy(organization_policy=organization.processing_policy)
