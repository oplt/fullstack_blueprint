"""Owner-scoped entity links; unknown names are never merged by label alone."""

from __future__ import annotations

import json
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.memory.entities import (
    TECHNOLOGY_ALIASES,
    canonical_entity,
    normalize_entity,
)
from backend.modules.memory.models import (
    MemoryEntity,
    MemoryEntityAlias,
    MemoryEntityLink,
    MemoryRegistry,
)

_KNOWN_LABELS = {normalize_entity(label) for label in TECHNOLOGY_ALIASES.values()}


def _scope_key(row: MemoryRegistry) -> str:
    if row.project_id:
        return f"project:{row.project_id}"
    if row.memory_level == "agent":
        return f"agent:{row.agent_id}"
    if row.memory_level == "session":
        return f"session:{row.run_id}"
    return "user"


class MemoryEntityIndex:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def replace(self, row: MemoryRegistry, labels: list[str]) -> None:
        await self.remove(row.id)
        if not row.user_id or row.status != "active":
            return
        scope_key = _scope_key(row)
        for value in labels[:32]:
            label = " ".join(value.split())[:80]
            if not label:
                continue
            canonical = canonical_entity(label)
            normalized = normalize_entity(canonical)
            # Technology aliases are curated. A person's name is not an identity.
            key = normalized if normalized in _KNOWN_LABELS else f"{row.id}:{normalized}"
            entity_id = str(uuid4())
            await self.db.execute(
                insert(MemoryEntity)
                .values(
                    id=entity_id,
                    owner_user_id=row.user_id,
                    scope_key=scope_key,
                    normalized_key=key,
                    canonical_label=canonical,
                    provenance_json=json.dumps({"registry_id": row.id}),
                )
                .on_conflict_do_nothing(constraint="uq_memory_entity_key")
            )
            entity_id = await self.db.scalar(
                select(MemoryEntity.id).where(
                    MemoryEntity.owner_user_id == row.user_id,
                    MemoryEntity.scope_key == scope_key,
                    MemoryEntity.normalized_key == key,
                )
            )
            if entity_id is None:
                raise RuntimeError("Memory entity creation failed")
            await self.db.execute(
                insert(MemoryEntityAlias)
                .values(
                    entity_id=entity_id,
                    normalized_alias=normalize_entity(label),
                    label=label,
                    provenance_json=json.dumps({"registry_id": row.id}),
                )
                .on_conflict_do_nothing()
            )
            await self.db.execute(
                insert(MemoryEntityLink)
                .values(
                    registry_id=row.id,
                    entity_id=entity_id,
                    owner_user_id=row.user_id,
                    provenance_json=json.dumps({"registry_id": row.id}),
                )
                .on_conflict_do_nothing()
            )

    async def remove(self, registry_id: str) -> None:
        entity_ids = list(
            (
                await self.db.scalars(
                    select(MemoryEntityLink.entity_id).where(
                        MemoryEntityLink.registry_id == registry_id
                    )
                )
            ).all()
        )
        await self.db.execute(
            delete(MemoryEntityLink).where(MemoryEntityLink.registry_id == registry_id)
        )
        if entity_ids:
            await self.db.execute(
                delete(MemoryEntity).where(
                    MemoryEntity.id.in_(entity_ids),
                    ~select(MemoryEntityLink.entity_id)
                    .where(MemoryEntityLink.entity_id == MemoryEntity.id)
                    .exists(),
                )
            )
