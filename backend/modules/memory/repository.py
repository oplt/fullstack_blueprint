from __future__ import annotations

import hashlib
import json
from contextlib import suppress
from datetime import UTC, datetime

from sqlalchemy import or_, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.core.pagination import DEFAULT_PAGE_LIMIT, paginate_scalars
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.domain import MemoryOperation
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.models import (
    MemoryAuditLog,
    MemoryExtractionReceipt,
    MemoryProviderPurgeTarget,
    MemoryRegistry,
)

_TOMBSTONE_STATUSES = frozenset({"rejected", "deleted", "expired", "delete_pending", "quarantined"})


def _scoped_lock_key(*parts: object) -> int:
    """Stable 64-bit advisory-lock identity; never process-random ``hash()``."""
    digest = hashlib.blake2b(
        json.dumps([str(part) for part in parts], separators=(",", ":")).encode(),
        digest_size=8,
    ).digest()
    return int.from_bytes(digest, "big", signed=True)


def independent_session_factory(
    db: AsyncSession,
) -> async_sessionmaker[AsyncSession] | None:
    """Short independent transaction factory for recovery writes."""
    bind = getattr(db, "bind", None)
    if bind is None:
        return None
    return async_sessionmaker(bind, expire_on_commit=False)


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
            self._verify_registration(
                existing,
                registry_id=registry_id,
                provider_instance_id=provider_instance_id,
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                memory_level=memory_level,
                memory_type=memory_type,
                scope=scope,
                consent_status=consent_status,
                status=status,
                version=version,
                supersedes_external_id=supersedes_external_id,
                content_hash=content_hash,
            )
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
        try:
            # Deterministic proposal IDs race across duplicate deliveries; a
            # savepoint keeps the caller's transaction usable after the conflict.
            async with self.db.begin_nested():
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
        except IntegrityError:
            if hasattr(self.db, "expunge"):
                with suppress(InvalidRequestError):
                    # Savepoint rollback may already have expunged the new row.
                    self.db.expunge(row)
            existing = None
            if registry_id is not None:
                existing = await self.get_by_registry_id(registry_id)
            if existing is None:
                existing = await self.get_by_external_id(external_memory_id)
            if existing is None:
                raise
            self._verify_registration(
                existing,
                registry_id=registry_id,
                provider_instance_id=provider_instance_id,
                user_id=user_id,
                agent_id=agent_id,
                run_id=run_id,
                project_id=project_id,
                memory_level=memory_level,
                memory_type=memory_type,
                scope=scope,
                consent_status=consent_status,
                status=status,
                version=version,
                supersedes_external_id=supersedes_external_id,
                content_hash=content_hash,
            )
            return existing
        return row

    def _verify_registration(
        self,
        existing: MemoryRegistry,
        *,
        registry_id: str | None,
        provider_instance_id: str | None,
        user_id: str | None,
        agent_id: str | None,
        run_id: str | None,
        project_id: str | None,
        memory_level: str,
        memory_type: str | None,
        scope: str | None,
        consent_status: str,
        status: str,
        version: int,
        supersedes_external_id: str | None,
        content_hash: str | None,
    ) -> None:
        if (
            (registry_id is not None and existing.id != registry_id)
            or existing.user_id != user_id
            or existing.agent_id != agent_id
            or existing.run_id != run_id
            or existing.project_id != project_id
            or existing.memory_level != memory_level
            or existing.memory_type != memory_type
            or existing.scope != scope
        ):
            raise ValueError("External memory ID conflicts with existing registry entry")
        tombstoned = registry_id is not None and existing.status in _TOMBSTONE_STATUSES
        if existing.content_hash != content_hash and not (
            tombstoned and existing.content_hash is None
        ):
            raise ValueError("External memory ID conflicts with existing registry entry")
        if registry_id is None:
            if (
                existing.status != status
                or existing.version != version
                or existing.supersedes_external_id != supersedes_external_id
                or existing.provider_instance_id != provider_instance_id
                or existing.consent_status != consent_status
            ):
                raise ValueError("External memory ID conflicts with existing registry entry")
        elif existing.consent_status != consent_status and not (
            consent_status == "implicit"
            and existing.consent_status == "explicit"
            and existing.approved_from_version is not None
        ):
            # Review may upgrade implicit consent to explicit; never downgrade it.
            raise ValueError("External memory ID conflicts with existing registry entry")

    async def claim_extraction(
        self, user_id: str, kind: str, source_ref: str, revision: str
    ) -> bool:
        # Staged proposals and this receipt must commit in the same transaction.
        key = hashlib.sha256(f"{kind}:{source_ref}:{revision}".encode()).hexdigest()
        statement = (
            insert(MemoryExtractionReceipt)
            .values(user_id=user_id, source_key=key)
            .on_conflict_do_nothing()
            .returning(MemoryExtractionReceipt.source_key)
        )
        return await self.db.scalar(statement) is not None

    async def lock_exact_duplicate_scope(
        self,
        *,
        user_id: str,
        content_hash: str,
        memory_level: str,
        memory_type: str,
        project_id: str | None,
        agent_id: str | None,
        scope: str | None = None,
    ) -> None:
        """Serialize scoped exact-dedup check and insert on PostgreSQL.

        Redis leases are advisory; this transaction-scoped lock is the durable
        guard against two manual native writes inserting the same content.
        """
        bind = getattr(self.db, "bind", None)
        dialect = getattr(bind, "dialect", None)
        if dialect is None or dialect.name != "postgresql":
            return
        key = _scoped_lock_key(
            user_id,
            memory_level,
            memory_type,
            project_id,
            agent_id,
            scope,
            content_hash,
        )
        await self.db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    async def lock_chain(self, *, user_id: str, root_registry_id: str) -> None:
        """Serialize correction/forget at the stable chain root on PostgreSQL."""
        bind = getattr(self.db, "bind", None)
        dialect = getattr(bind, "dialect", None)
        if dialect is None or dialect.name != "postgresql":
            return
        key = _scoped_lock_key("memory-chain", user_id, root_registry_id)
        await self.db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    async def finalize_staged_registry(
        self,
        registry_id: str,
        *,
        operation_id: str,
        user_id: str,
        version: int,
        external_memory_id: str,
        provider_instance_id: str | None,
        content: str,
        provenance: dict | None,
        entities: list[str] | None,
    ) -> MemoryRegistry:
        """Adopt a durably staged remote operation into the active registry."""
        row = await self.db.get(
            MemoryRegistry, registry_id, with_for_update=True, populate_existing=True
        )
        if (
            row is None
            or row.status != "confirming"
            or row.user_id != user_id
            or row.version != version
            or row.provider_instance_id != provider_instance_id
            or row.external_memory_id != f"operation:{operation_id}"
        ):
            raise ValueError("Remote memory operation is no longer staged")
        row.external_memory_id = external_memory_id
        row.provider_instance_id = provider_instance_id
        row.status = "active"
        row.proposal_content = None
        row.provenance_json = json.dumps(provenance or {}, ensure_ascii=True)
        await self.db.flush()
        await MemoryCandidateIndex(self.db).replace(
            row.id,
            user_id=row.user_id,
            content=content,
            identity=(provenance or {}).get("canonical_identity"),
        )
        await MemoryEntityIndex(self.db).replace(row, entities or [])
        return row

    async def enqueue_purge_target(
        self,
        *,
        external_memory_id: str,
        provider_instance_id: str | None = None,
    ) -> None:
        """Durably retain detached provider cleanup without exposing content."""
        await self.db.execute(
            insert(MemoryProviderPurgeTarget)
            .values(
                external_memory_id=external_memory_id,
                provider_instance_id=provider_instance_id,
                purge_after=datetime.now(UTC),
                created_at=datetime.now(UTC),
                purge_attempts=0,
            )
            .on_conflict_do_nothing(constraint="uq_memory_purge_destination")
        )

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

    async def get_by_registry_id(self, registry_id: str) -> MemoryRegistry | None:
        result = await self.db.execute(
            select(MemoryRegistry)
            .where(MemoryRegistry.id == registry_id)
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
        self,
        external_memory_id: str,
        corrected_by_external_id: str,
        *,
        expected_version: int | None = None,
    ) -> MemoryRegistry | None:
        if external_memory_id == corrected_by_external_id:
            return None
        successor = await self.get_by_external_id(corrected_by_external_id)
        row = await self.db.scalar(
            select(MemoryRegistry)
            .where(MemoryRegistry.external_memory_id == external_memory_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None or row.status != "active" or successor is None:
            return None
        if expected_version is not None and row.version != expected_version:
            return None
        if (
            successor.version != row.version + 1
            or successor.supersedes_external_id != row.external_memory_id
            or successor.user_id != row.user_id
            or successor.agent_id != row.agent_id
            or successor.run_id != row.run_id
            or successor.project_id != row.project_id
            or successor.memory_level != row.memory_level
            or successor.scope != row.scope
        ):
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
            or row.scope != successor.scope
        ):
            raise ValueError("Cannot supersede memory across scopes")
        if (
            successor.version != row.version + 1
            or successor.supersedes_external_id != row.external_memory_id
        ):
            raise ValueError("Supersession requires a reciprocal next version")
        row.status = "superseded"
        row.corrected_by_external_id = superseded_by_external_id
        row.updated_at = datetime.now(UTC)
        await self.db.flush()
        return row

    async def find_active_duplicates(  # noqa: C901, PLR0912 - explicit dedup filters
        self,
        *,
        user_id: str,
        content_hash: str,
        project_id: str | None = None,
        memory_level: str | None = None,
        memory_type: str | None = None,
        agent_id: str | None = None,
        scope: str | None = None,
        consent_status: str | None = None,
        provider_is_native: bool | None = None,
        provider_instance_id: str | None = None,
        valid_from: datetime | None = None,
        limit: int = 50,
    ) -> list[MemoryRegistry]:
        """Ordered exact-candidate query with scope, consent and provider filters."""
        stmt = select(MemoryRegistry).where(
            MemoryRegistry.user_id == user_id,
            MemoryRegistry.content_hash == content_hash,
            MemoryRegistry.status == "active",
            MemoryRegistry.consent_status != "withdrawn",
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
        if scope is not None:
            stmt = stmt.where(MemoryRegistry.scope == scope)
        if consent_status is not None:
            if consent_status == "explicit":
                stmt = stmt.where(MemoryRegistry.consent_status == "explicit")
            else:
                stmt = stmt.where(MemoryRegistry.consent_status.in_(["implicit", "explicit"]))
        if provider_is_native is True:
            stmt = stmt.where(MemoryRegistry.provider_instance_id.is_(None))
        elif provider_instance_id is not None:
            stmt = stmt.where(MemoryRegistry.provider_instance_id == provider_instance_id)
        elif provider_is_native is False:
            return []
        if valid_from is None:
            stmt = stmt.where(MemoryRegistry.valid_from.is_(None))
        else:
            stmt = stmt.where(MemoryRegistry.valid_from == valid_from)
        stmt = stmt.order_by(MemoryRegistry.created_at.desc(), MemoryRegistry.id.desc()).limit(
            min(max(1, limit), 200)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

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
        rows = await self.find_active_duplicates(
            user_id=user_id,
            content_hash=content_hash,
            project_id=project_id,
            memory_level=memory_level,
            memory_type=memory_type,
            agent_id=agent_id,
            limit=1,
        )
        return rows[0] if rows else None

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

    async def list_for_user_batch(
        self,
        user_id: str,
        *,
        cutoff: datetime,
        after: tuple[datetime, str] | None = None,
        limit: int = 200,
    ) -> list[MemoryRegistry]:
        """Keyset batch for delete-all; rows are hidden before slow provider I/O."""
        stmt = select(MemoryRegistry).where(
            MemoryRegistry.user_id == user_id,
            MemoryRegistry.status.not_in(("deleted", "delete_pending")),
            MemoryRegistry.created_at <= cutoff,
        )
        if after is not None:
            stmt = stmt.where(tuple_(MemoryRegistry.created_at, MemoryRegistry.id) < after)
        stmt = stmt.order_by(MemoryRegistry.created_at.desc(), MemoryRegistry.id.desc()).limit(
            min(max(1, limit), 500)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def user_owns_memory(self, user_id: str, external_memory_id: str) -> bool:
        row = await self.get_by_external_id(external_memory_id)
        if not row or row.status != "active":
            return False
        if row.memory_level == "agent" and row.user_id is None:
            return False
        return row.user_id == user_id
