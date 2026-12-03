"""Bounded, retryable expiry and provider purge for durable memory records."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.modules.memory.cache import invalidate_memory_search_cache
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.models import MemoryProviderPurgeTarget, MemoryRegistry
from backend.modules.memory.provider import Mem0Client
from backend.modules.memory.telemetry import memory_purge_failed, memory_purge_pending
from backend.modules.memory.vector_store import NATIVE_PREFIX, NativeMemoryProvider

logger = logging.getLogger(__name__)
EXPIRABLE_STATUSES = ("active", "pending_confirmation", "corrected", "superseded")
PURGE_LEASE_SECONDS = 300


class MemoryLifecycle:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], config: MemoryConfig):
        self.sessions = sessions
        self.config = config

    def _provider(self, db: AsyncSession):
        if self.config.provider_kind == "postgres":
            return NativeMemoryProvider(db, self.config)
        return Mem0Client(self.config)

    async def claim_due(self, *, limit: int = 100) -> int:
        """Tombstone expired records before any provider I/O."""
        now = datetime.now(UTC)
        due = or_(
            and_(
                MemoryRegistry.status.in_(EXPIRABLE_STATUSES),
                MemoryRegistry.expires_at <= now,
            ),
            and_(
                MemoryRegistry.status == "pending_confirmation",
                MemoryRegistry.review_expires_at <= now,
            ),
        )
        async with self.sessions() as db, db.begin():
            rows = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(due)
                        .order_by(
                            func.coalesce(
                                MemoryRegistry.expires_at,
                                MemoryRegistry.review_expires_at,
                            ),
                            MemoryRegistry.id,
                        )
                        .limit(min(max(1, limit), 200))
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            owners = {row.user_id for row in rows if row.user_id}
            index = MemoryCandidateIndex(db)
            entities = MemoryEntityIndex(db)
            for row in rows:
                row.status = "delete_pending"
                row.redact_content_metadata()
                row.purge_after = now
                row.purge_attempts = 0
                await index.remove(row.id)
                await entities.remove(row.id)
        await self._invalidate(owners)
        return len(rows)

    async def purge_due(self, *, limit: int = 100) -> int:
        """Lease due tombstones so a crashed worker can be retried."""
        now = datetime.now(UTC)
        async with self.sessions() as db, db.begin():
            rows = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(
                            MemoryRegistry.status == "delete_pending",
                            or_(
                                MemoryRegistry.purge_after.is_(None),
                                MemoryRegistry.purge_after <= now,
                            ),
                        )
                        .order_by(MemoryRegistry.purge_after, MemoryRegistry.id)
                        .limit(min(max(1, limit), 200))
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            leases = []
            for row in rows:
                row.purge_attempts += 1
                row.purge_after = now + timedelta(seconds=PURGE_LEASE_SECONDS)
                leases.append((row.id, row.purge_attempts, row.user_id))
        purged = 0
        for row_id, attempt, owner in leases:
            try:
                if await self._purge_one(row_id, attempt):
                    purged += 1
                    await self._invalidate({owner} if owner else set())
            except Exception:
                memory_purge_failed.inc()
                logger.warning("Memory provider purge failed; retry scheduled")
                await self._retry(row_id, attempt)
        purged += await self._purge_detached(limit=limit)
        async with self.sessions() as db:
            registry_pending = await db.scalar(
                select(func.count())
                .select_from(MemoryRegistry)
                .where(MemoryRegistry.status == "delete_pending")
            )
            detached_pending = await db.scalar(
                select(func.count()).select_from(MemoryProviderPurgeTarget)
            )
        memory_purge_pending.set((registry_pending or 0) + (detached_pending or 0))
        return purged

    async def _purge_detached(self, *, limit: int) -> int:
        now = datetime.now(UTC)
        async with self.sessions() as db, db.begin():
            rows = list(
                (
                    await db.scalars(
                        select(MemoryProviderPurgeTarget)
                        .where(MemoryProviderPurgeTarget.purge_after <= now)
                        .order_by(
                            MemoryProviderPurgeTarget.purge_after,
                            MemoryProviderPurgeTarget.external_memory_id,
                        )
                        .limit(min(max(1, limit), 200))
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            leases = []
            for row in rows:
                row.purge_attempts += 1
                row.purge_after = now + timedelta(seconds=PURGE_LEASE_SECONDS)
                leases.append(
                    (row.external_memory_id, row.provider_instance_id, row.purge_attempts)
                )
        purged = 0
        for external_id, instance_id, attempt in leases:
            try:
                if self.config.provider_kind not in {"mem0_hosted", "mem0_oss"}:
                    raise RuntimeError("Remote memory provider unavailable for detached purge")
                provider = Mem0Client(self.config)
                if instance_id is None or provider.instance_id != instance_id:
                    raise RuntimeError("Remote memory provider identity does not match target")
                await provider.delete(external_id)
                async with self.sessions() as db, db.begin():
                    result = await db.execute(
                        delete(MemoryProviderPurgeTarget).where(
                            MemoryProviderPurgeTarget.external_memory_id == external_id,
                            MemoryProviderPurgeTarget.purge_attempts == attempt,
                        )
                    )
                    purged += result.rowcount or 0
            except Exception:
                memory_purge_failed.inc()
                logger.warning("Detached memory provider purge failed; retry scheduled")
                async with self.sessions() as db, db.begin():
                    row = await db.get(MemoryProviderPurgeTarget, external_id, with_for_update=True)
                    if row and row.purge_attempts == attempt:
                        row.purge_after = datetime.now(UTC) + timedelta(
                            seconds=min(60 * 2 ** min(attempt, 6), 3600)
                        )
        return purged

    async def _purge_one(self, row_id: str, attempt: int) -> bool:
        async with self.sessions() as db:
            row = await db.get(MemoryRegistry, row_id)
            if row is None or row.status != "delete_pending" or row.purge_attempts != attempt:
                return False
            external_id = row.external_memory_id
            instance_id = row.provider_instance_id
        native = external_id.startswith(NATIVE_PREFIX)
        proposal = external_id.startswith("proposal:")
        if not proposal and native != (self.config.provider_kind == "postgres"):
            raise RuntimeError("Memory purge provider does not match stored record")
        if not native and not proposal:
            # The tombstone and lease are durable before remote provider I/O.
            async with self.sessions() as db:
                provider = self._provider(db)
                if instance_id is not None and provider.instance_id != instance_id:
                    raise RuntimeError("Memory purge provider identity changed")
                await provider.delete(external_id)
        async with self.sessions() as db, db.begin():
            row = await db.scalar(
                select(MemoryRegistry).where(MemoryRegistry.id == row_id).with_for_update()
            )
            if row is None or row.status != "delete_pending" or row.purge_attempts != attempt:
                return False
            if native:
                await self._provider(db).delete(external_id)
            row.status = "deleted"
            row.redact_content_metadata()
            row.deleted_at = datetime.now(UTC)
            row.purge_after = None
        return True

    async def _retry(self, row_id: str, attempt: int) -> None:
        async with self.sessions() as db, db.begin():
            row = await db.scalar(
                select(MemoryRegistry).where(MemoryRegistry.id == row_id).with_for_update()
            )
            if row and row.status == "delete_pending" and row.purge_attempts == attempt:
                row.purge_after = datetime.now(UTC) + timedelta(
                    seconds=min(60 * 2 ** min(attempt, 6), 3600)
                )

    @staticmethod
    async def _invalidate(owners: set[str]) -> None:
        for user_id in owners:
            try:
                await invalidate_memory_search_cache(user_id=user_id)
            except Exception:
                logger.warning("Memory cache invalidation unavailable after lifecycle commit")
