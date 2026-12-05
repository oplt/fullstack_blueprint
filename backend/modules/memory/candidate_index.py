"""A bounded derived index for lexical and canonical identity candidate lookup."""

import hashlib
import json
import re
from datetime import UTC, datetime

from sqlalchemy import case, delete, func, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.memory.models import MemoryCandidateKey, MemoryRegistry
from backend.modules.memory.ranking import lexical_terms

_NATIVE_PREFIX = "native:"


def _keys(user_id: str, content: str, identity: dict | None) -> set[str]:
    tokens = set(re.findall(r"[\w-]{2,}", content[:4000].casefold()))
    values = [f"token:{token}" for token in sorted(tokens)[:128]]
    if identity and identity.get("subject") and identity.get("predicate"):
        values.append(
            "identity:"
            + json.dumps(
                [
                    str(identity["subject"]).strip().casefold(),
                    str(identity["predicate"]).strip().casefold(),
                ],
                ensure_ascii=False,
            )
        )
    return {hashlib.sha256(f"{user_id}\0{value}".encode()).hexdigest() for value in values}


class MemoryCandidateIndex:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def remove(self, registry_id: str) -> None:
        await self.db.execute(
            delete(MemoryCandidateKey).where(
                MemoryCandidateKey.registry_id == registry_id,
            )
        )

    async def replace(
        self,
        registry_id: str,
        *,
        user_id: str,
        content: str,
        identity: dict | None = None,
    ) -> None:
        await self.remove(registry_id)
        keys = _keys(user_id, content, identity)
        if keys:
            await self.db.execute(
                insert(MemoryCandidateKey),
                [{"registry_id": registry_id, "lookup_key": key} for key in sorted(keys)],
            )

    async def find(  # noqa: PLR0913 - explicit authenticated scope and query channels
        self,
        *,
        user_id: str,
        level: str,
        memory_type: str | None,
        agent_id: str,
        run_id: str | None,
        project_id: str | None,
        content: str,
        identity: dict | None,
        limit: int,
        as_of: datetime | None = None,
        consent_required: bool = True,
        native_only: bool = False,
        provider_instance_id: str | None = None,
    ) -> list[str]:
        keys = _keys(user_id, " ".join(sorted(lexical_terms(content))), identity)
        if not keys:
            return []
        if not native_only and provider_instance_id is None:
            # Remote lexical lookup without a verified stored identity fails closed.
            return []
        registry = MemoryRegistry
        stmt = (
            select(registry.external_memory_id)
            .join(MemoryCandidateKey, MemoryCandidateKey.registry_id == registry.id)
            .where(
                MemoryCandidateKey.lookup_key.in_(keys),
                registry.user_id == user_id,
                registry.memory_level == level,
                registry.status == "active",
                registry.project_id == project_id,
                registry.consent_status != "withdrawn",
                or_(registry.expires_at.is_(None), registry.expires_at > datetime.now(UTC)),
            )
        )
        if consent_required:
            stmt = stmt.where(registry.consent_status == "explicit")
        if native_only:
            stmt = stmt.where(registry.external_memory_id.startswith(_NATIVE_PREFIX))
        elif provider_instance_id is not None:
            stmt = stmt.where(registry.provider_instance_id == provider_instance_id)
        if memory_type is not None:
            stmt = stmt.where(registry.memory_type == memory_type)
        if as_of is not None:
            stmt = stmt.where(or_(registry.valid_from.is_(None), registry.valid_from <= as_of))
        if level == "agent":
            stmt = stmt.where(registry.agent_id == agent_id)
        if level == "session":
            stmt = stmt.where(registry.run_id == run_id, registry.agent_id == agent_id)
        identity_keys = _keys(user_id, "", identity)
        identity_match = func.max(
            case((MemoryCandidateKey.lookup_key.in_(identity_keys), 1), else_=0)
        )
        stmt = (
            stmt.group_by(registry.id, registry.external_memory_id)
            .order_by(identity_match.desc(), func.count().desc(), registry.id)
            .limit(min(max(1, limit), 50))
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())
