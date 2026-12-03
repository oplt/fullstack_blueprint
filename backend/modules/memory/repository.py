from __future__ import annotations

import json
from datetime import UTC, datetime

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.pagination import DEFAULT_PAGE_LIMIT, paginate_scalars
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.domain import MemoryOperation
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.models import MemoryAuditLog, MemoryRegistry


class MemoryAuditRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def log_operation(
        self,
        *,
        user_id: str | None,
        agent_id: str | None,
        run_id: str | None,
        project_id: str | None,
        operation: MemoryOperation,
        external_memory_id: str | None,
        memory_level: str | None,
        memory_type: str | None,
        metadata: dict | None,
        source_ref: str | None,
    ) -> MemoryAuditLog:
        entry = MemoryAuditLog(
            user_id=user_id,
            agent_id=agent_id,
            run_id=run_id,
            project_id=project_id,
            operation=operation.value,
            external_memory_id=external_memory_id,
            memory_level=memory_level,
            memory_type=memory_type,
            metadata_json=json.dumps(metadata or {}, ensure_ascii=True),
            source_ref=source_ref,
        )
        self.db.add(entry)
        await self.db.flush()
        return entry

    async def list_for_user(
        self,
        user_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[MemoryAuditLog], int]:
        stmt = (
            select(MemoryAuditLog)
            .where(MemoryAuditLog.user_id == user_id)
            .order_by(MemoryAuditLog.created_at.desc())
        )
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)

    async def list_for_memory(
        self,
        *,
        user_id: str | None,
        external_memory_id: str,
        registry_id: str | None = None,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ) -> tuple[list[MemoryAuditLog], int]:
        aliases = [external_memory_id]
        if registry_id:
            aliases.extend([f"proposal:{registry_id}", f"registry:{registry_id}"])
        stmt = select(MemoryAuditLog).where(MemoryAuditLog.external_memory_id.in_(aliases))
        if user_id is not None:
            stmt = stmt.where(MemoryAuditLog.user_id == user_id)
        stmt = stmt.order_by(MemoryAuditLog.created_at.desc(), MemoryAuditLog.id.desc())
        return await paginate_scalars(self.db, stmt, limit=limit, offset=offset)


class MemoryRegistryRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def quarantine(self, external_memory_id: str) -> None:
        from backend.core.db.session import SessionLocal  # noqa: PLC0415 - independent read-side UoW

        async with SessionLocal() as database, database.begin():
            await database.execute(
                update(MemoryRegistry)
                .where(
                    MemoryRegistry.external_memory_id == external_memory_id,
                    MemoryRegistry.status == "active",
                )
                .values(status="quarantined", conflict_status="content_hash_mismatch")
            )

    async def register(
        self,
        *,
        external_memory_id: str,
        provider_instance_id: str | None = None,
        user_id: str | None,
        agent_id: str | None,
        run_id: str | None,
        project_id: str | None,
        memory_level: str,
        memory_type: str | None,
        scope: str | None = None,
        confidence: float = 0.0,
        consent_status: str = "implicit",
        retention_policy: str = "default",
        expires_at: datetime | None = None,
        valid_from: datetime | None = None,
        privacy: str = "normal",
        version: int = 1,
        supersedes_external_id: str | None = None,
        content_hash: str | None = None,
        provenance: dict | None = None,
        status: str = "active",
        content: str | None = None,
        occurred_at: datetime | None = None,
        last_confirmed_at: datetime | None = None,
        importance: float = 0.5,
        entities: list[str] | None = None,
        proposal_content: str | None = None,
        registry_id: str | None = None,
        review_expires_at: datetime | None = None,
    ) -> MemoryRegistry:
        existing = await self.get_by_external_id(external_memory_id)
        if existing:
            if (
                existing.user_id != user_id
                or existing.agent_id != agent_id
                or existing.run_id != run_id
                or existing.project_id != project_id
                or existing.memory_level != memory_level
                or existing.scope != scope
                or existing.content_hash != content_hash
                or existing.status != status
                or existing.version != version
                or existing.supersedes_external_id != supersedes_external_id
                or existing.provider_instance_id != provider_instance_id
            ):
                raise ValueError("External memory ID conflicts with existing registry entry")
            return existing

        row = MemoryRegistry(
            id=registry_id,
            external_memory_id=external_memory_id,
            provider_instance_id=provider_instance_id,
            user_id=user_id,
            agent_id=agent_id,
            run_id=run_id,
            project_id=project_id,
            memory_level=memory_level,
            memory_type=memory_type,
            scope=scope,
            confidence=confidence,
            consent_status=consent_status,
            retention_policy=retention_policy,
            expires_at=expires_at,
            valid_from=valid_from,
            privacy=privacy,
            version=version,
            supersedes_external_id=supersedes_external_id,
            content_hash=content_hash,
            provenance_json=json.dumps(provenance or {}, ensure_ascii=True),
            status=status,
            occurred_at=occurred_at,
            last_confirmed_at=last_confirmed_at,
            importance=importance,
            entities_json=json.dumps(entities or []),
            proposal_content=proposal_content,
            review_expires_at=review_expires_at,
        )
        self.db.add(row)
        await self.db.flush()
        if content is not None and user_id is not None and status == "active":
            await MemoryCandidateIndex(self.db).replace(
                row.id,
                user_id=user_id,
                content=content,
                identity=(provenance or {}).get("canonical_identity"),
            )
            await MemoryEntityIndex(self.db).replace(row, entities or [])
        return row

    async def get_by_external_id(self, external_memory_id: str) -> MemoryRegistry | None:
        identity = (
            MemoryRegistry.id == external_memory_id.removeprefix("registry:")
            if external_memory_id.startswith("registry:")
            else MemoryRegistry.external_memory_id == external_memory_id
        )
        result = await self.db.execute(
            select(MemoryRegistry)
            .where(
                identity,
            )
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def get_successor(self, external_memory_id: str) -> MemoryRegistry | None:
        result = await self.db.execute(
            select(MemoryRegistry).where(
                MemoryRegistry.supersedes_external_id == external_memory_id
            )
        )
        return result.scalar_one_or_none()

    async def get_active_by_external_ids(
        self, external_memory_ids: list[str]
    ) -> list[MemoryRegistry]:
        if not external_memory_ids:
            return []
        result = await self.db.execute(
            select(MemoryRegistry).where(
                MemoryRegistry.external_memory_id.in_(external_memory_ids),
                MemoryRegistry.status == "active",
            )
        )
        return list(result.scalars().all())

    async def mark_deleted(self, external_memory_id: str) -> MemoryRegistry | None:
        row = await self.get_by_external_id(external_memory_id)
        if not row:
            return None
        row.status = "deleted"
        row.redact_content_metadata()
        row.deleted_at = datetime.now(UTC)
        row.updated_at = datetime.now(UTC)
        await self.db.flush()
        return row

    async def mark_delete_pending(self, external_memory_id: str) -> MemoryRegistry | None:
        row = await self.get_by_external_id(external_memory_id)
        if not row:
            return None
        row.status = "delete_pending"
        row.redact_content_metadata()
        await MemoryCandidateIndex(self.db).remove(row.id)
        await MemoryEntityIndex(self.db).remove(row.id)
        row.updated_at = datetime.now(UTC)
        await self.db.flush()
        return row

    async def mark_corrected(
        self, external_memory_id: str, corrected_by_external_id: str
    ) -> MemoryRegistry | None:
        row = await self.get_by_external_id(external_memory_id)
        if not row:
            return None
        row.status = "corrected"
        row.corrected_by_external_id = corrected_by_external_id
        row.updated_at = datetime.now(UTC)
        await self.db.flush()
        return row

    async def mark_superseded(
        self, external_memory_id: str, superseded_by_external_id: str
    ) -> MemoryRegistry | None:
        """Exclude an outdated memory from retrieval while preserving history."""

        if external_memory_id == superseded_by_external_id:
            return None
        row = await self.get_by_external_id(external_memory_id)
        successor = await self.get_by_external_id(superseded_by_external_id)
        if not row or not successor or row.status != "active" or successor.status != "active":
            return None
        if (
            row.user_id != successor.user_id
            or row.agent_id != successor.agent_id
            or row.run_id != successor.run_id
            or row.project_id != successor.project_id
            or row.memory_level != successor.memory_level
        ):
            raise ValueError("Cannot supersede memory across scopes")
        row.status = "superseded"
        row.corrected_by_external_id = superseded_by_external_id
        row.updated_at = datetime.now(UTC)
        await self.db.flush()
        return row

    async def find_active_by_content_hash(
        self,
        *,
        user_id: str,
        content_hash: str,
        project_id: str | None = None,
        memory_level: str | None = None,
        memory_type: str | None = None,
        agent_id: str | None = None,
    ) -> MemoryRegistry | None:
        """Exact-duplicate lookup scoped to the owning user, level and project."""

        stmt = select(MemoryRegistry).where(
            MemoryRegistry.user_id == user_id,
            MemoryRegistry.content_hash == content_hash,
            MemoryRegistry.status == "active",
            or_(MemoryRegistry.expires_at.is_(None), MemoryRegistry.expires_at > datetime.now(UTC)),
        )
        if project_id is None:
            stmt = stmt.where(MemoryRegistry.project_id.is_(None))
        else:
            stmt = stmt.where(MemoryRegistry.project_id == project_id)
        if memory_level is not None:
            stmt = stmt.where(MemoryRegistry.memory_level == memory_level)
        if memory_type is not None:
            stmt = stmt.where(MemoryRegistry.memory_type == memory_type)
        if agent_id is not None:
            stmt = stmt.where(MemoryRegistry.agent_id == agent_id)
        result = await self.db.execute(stmt.limit(1))
        return result.scalar_one_or_none()

    async def exists_for_owner(
        self,
        *,
        user_id: str,
        content_hash: str,
        project_id: str | None = None,
        memory_level: str | None = None,
        memory_type: str | None = None,
        agent_id: str | None = None,
    ) -> bool:
        return (
            await self.find_active_by_content_hash(
                user_id=user_id,
                content_hash=content_hash,
                project_id=project_id,
                memory_level=memory_level,
                memory_type=memory_type,
                agent_id=agent_id,
            )
            is not None
        )

    async def list_for_user(
        self,
        user_id: str,
        *,
        memory_level: str | None = None,
        project_id: str | None = None,
    ) -> list[MemoryRegistry]:
        stmt = select(MemoryRegistry).where(
            MemoryRegistry.user_id == user_id,
            MemoryRegistry.status != "deleted",
        )
        if memory_level:
            stmt = stmt.where(MemoryRegistry.memory_level == memory_level)
        if project_id:
            stmt = stmt.where(MemoryRegistry.project_id == project_id)
        stmt = stmt.order_by(MemoryRegistry.created_at.desc())
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def user_owns_memory(self, user_id: str, external_memory_id: str) -> bool:
        row = await self.get_by_external_id(external_memory_id)
        if not row or row.status != "active":
            return False
        if row.memory_level == "agent" and row.user_id is None:
            return False
        return row.user_id == user_id
