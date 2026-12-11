"""Bounded, retryable expiry and provider purge for durable memory records."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.memory.cache import invalidate_memory_search_cache
from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.models import (
    MemoryProviderPurgeTarget,
    MemoryRegistry,
    NativeMemoryImport,
)
from backend.modules.memory.provider import Mem0Client
from backend.modules.memory.repository import MemoryRegistryRepository
from backend.modules.memory.sources import MemorySourceRepository
from backend.modules.memory.telemetry import (
    memory_approval_uncertain_pending,
    memory_purge_failed,
    memory_purge_pending,
)
from backend.modules.memory.vector_store import (
    NATIVE_PREFIX,
    delete_native_registry_rows,
)

logger = logging.getLogger(__name__)
EXPIRABLE_STATUSES = ("active", "pending_confirmation", "corrected", "superseded")
UNCERTAIN_STATUSES = ("confirming", "approval_uncertain")
PURGE_LEASE_SECONDS = 300
UNCERTAIN_GRACE_SECONDS = 600


def _operation_id(row: MemoryRegistry) -> str | None:
    external_id = row.external_memory_id or ""
    if external_id.startswith("operation:"):
        return external_id.removeprefix("operation:")
    try:
        provenance = json.loads(row.provenance_json or "{}")
    except (ValueError, TypeError):
        provenance = {}
    operation_id = provenance.get("operation_id") if isinstance(provenance, dict) else None
    return str(operation_id) if operation_id else None


class MemoryLifecycle:
    def __init__(self, sessions: Callable[[], AsyncSession], config: MemoryConfig):
        self.sessions = sessions
        self.config = config

    async def _delete_remote(self, external_id: str, stored_instance: str | None) -> None:
        if not stored_instance or self.config.provider_kind not in {"mem0_hosted", "mem0_oss"}:
            raise RuntimeError("Stored remote provider requires reconciliation")
        provider = Mem0Client(self.config)
        if provider.instance_id != stored_instance:
            raise RuntimeError("Remote provider does not match stored identity")
        await provider.delete(external_id)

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
            repo = MemoryRegistryRepository(db)
            for row in rows:
                mapping = await db.get(NativeMemoryImport, row.id)
                if mapping is not None:
                    await repo.enqueue_purge_target(
                        external_memory_id=mapping.original_external_id,
                        provider_instance_id=mapping.original_provider_id,
                    )
                    mapping.purge_on_delete = False
                    await db.delete(mapping)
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

    async def reconcile_uncertain(self, *, limit: int = 100) -> int:
        """Reconcile stale in-flight approvals without guessing remote writes."""
        now = datetime.now(UTC)
        cutoff = now - timedelta(seconds=UNCERTAIN_GRACE_SECONDS)
        handled = 0
        async with self.sessions() as db, db.begin():
            rows = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(
                            MemoryRegistry.status.in_(UNCERTAIN_STATUSES),
                            MemoryRegistry.updated_at <= cutoff,
                        )
                        .order_by(MemoryRegistry.updated_at, MemoryRegistry.id)
                        .limit(min(max(1, limit), 200))
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            repo = MemoryRegistryRepository(db)
            for row in rows:
                external_id = row.external_memory_id or ""
                known_remote = bool(external_id) and not external_id.startswith(
                    ("proposal:", "operation:", "native:")
                )
                operation_id = _operation_id(row)
                if known_remote:
                    # Known provider ID: retain detached cleanup and hide locally.
                    await repo.enqueue_purge_target(
                        external_memory_id=external_id,
                        provider_instance_id=row.provider_instance_id,
                    )
                    row.status = "delete_pending"
                    row.redact_content_metadata()
                    row.purge_after = now
                    row.purge_attempts = 0
                    handled += 1
                elif operation_id:
                    # Unknown provider ID: keep an actionable operation marker for
                    # explicit operator reconciliation; never delete by guess.
                    await repo.enqueue_purge_target(
                        external_memory_id=f"operation:{operation_id}",
                        provider_instance_id=row.provider_instance_id,
                    )
                    row.status = "delete_pending"
                    row.redact_content_metadata()
                    row.purge_after = now
                    row.purge_attempts = 0
                    handled += 1
                else:
                    # Legacy uncertainty without identifiers: hide content and
                    # surface the backlog instead of inventing a provider target.
                    row.status = "approval_uncertain"
                    row.redact_content_metadata()
                    row.updated_at = now
                    handled += 1
        async with self.sessions() as db:
            uncertain = await db.scalar(
                select(func.count())
                .select_from(MemoryRegistry)
                .where(MemoryRegistry.status.in_(UNCERTAIN_STATUSES))
            )
        memory_approval_uncertain_pending.set(uncertain or 0)
        return handled

    async def redact_stale_tombstones(self, *, limit: int = 100) -> int:
        """Bounded cleanup for legacy rejected/deleted/expired proposal evidence."""
        async with self.sessions() as db, db.begin():
            rows = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(MemoryRegistry.status.in_(["rejected", "deleted", "expired"]))
                        .order_by(MemoryRegistry.updated_at, MemoryRegistry.id)
                        .limit(min(max(1, limit), 200))
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            index, entities = MemoryCandidateIndex(db), MemoryEntityIndex(db)
            for row in rows:
                row.redact_content_metadata()
                row.proposal_content = None
                row.review_expires_at = None
                row.occurred_at = None
                row.last_confirmed_at = None
                await index.remove(row.id)
                await entities.remove(row.id)
        return len(rows)

    async def invalidate_revoked_sources(self, *, limit: int = 100) -> int:
        """Invalidate pending proposals whose canonical source is gone or changed."""
        now = datetime.now(UTC)
        invalidated = 0
        async with self.sessions() as db, db.begin():
            rows = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(MemoryRegistry.status == "pending_confirmation")
                        .order_by(MemoryRegistry.updated_at, MemoryRegistry.id)
                        .limit(min(max(1, limit), 200))
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            source_repo = MemorySourceRepository(db)
            index, entities = MemoryCandidateIndex(db), MemoryEntityIndex(db)
            for row in rows:
                try:
                    provenance = json.loads(row.provenance_json or "{}")
                except (TypeError, ValueError):
                    continue
                if not isinstance(provenance, dict):
                    continue
                checks: list[tuple[str, str | None, str | None, str | None]] = []
                evidence = provenance.get("evidence")
                if isinstance(evidence, list):
                    checks.extend(
                        (
                            entry["source_message_id"],
                            entry.get("revision"),
                            entry.get("kind"),
                            entry.get("source_item_id"),
                        )
                        for entry in evidence
                        if isinstance(entry, dict)
                        and isinstance(entry.get("source_message_id"), str)
                    )
                if not checks and isinstance(provenance.get("source_ref"), str):
                    checks.append(
                        (
                            provenance["source_ref"],
                            provenance.get("source_revision"),
                            None,
                            None,
                        )
                    )
                revoked = False
                for message_id, revision, source_kind, source_item_id in checks:
                    source = await source_repo.resolve_source(
                        user_id=row.user_id or "",
                        message_id=message_id,
                        project_id=row.project_id,
                        run_id=row.run_id,
                        agent_id=row.agent_id or "default",
                        source_kind=source_kind,
                        source_item_id=source_item_id,
                    )
                    if source is None or (revision and source.get("revision") != revision):
                        revoked = True
                        break
                if not revoked:
                    continue
                row.status = "delete_pending"
                row.redact_content_metadata()
                row.purge_after = now
                row.purge_attempts = 0
                await index.remove(row.id)
                await entities.remove(row.id)
                invalidated += 1
        return invalidated

    async def _source_checks(
        self, provenance: Any
    ) -> list[tuple[str, str | None, str | None, str | None]]:
        """Extract (message_id, revision, kind, source_item_id) from provenance."""
        if not isinstance(provenance, dict):
            return []
        checks: list[tuple[str, str | None, str | None, str | None]] = []
        evidence = provenance.get("evidence")
        if isinstance(evidence, list):
            checks.extend(
                (
                    entry["source_message_id"],
                    entry.get("revision"),
                    entry.get("kind"),
                    entry.get("source_item_id"),
                )
                for entry in evidence
                if isinstance(entry, dict) and isinstance(entry.get("source_message_id"), str)
            )
        if not checks and isinstance(provenance.get("source_ref"), str):
            checks.append(
                (
                    provenance["source_ref"],
                    provenance.get("source_revision"),
                    None,
                    None,
                )
            )
        return checks

    async def _enqueue_external_purge(
        self,
        row: MemoryRegistry,
        repo: MemoryRegistryRepository,
    ) -> None:
        """Queue remote purge for a row whose source was revoked."""
        external_id = row.external_memory_id or ""
        instance_id = row.provider_instance_id
        if external_id and not external_id.startswith(("proposal:", "operation:", "native:")):
            await repo.enqueue_purge_target(
                external_memory_id=external_id,
                provider_instance_id=instance_id,
            )
        elif external_id.startswith(("proposal:", "operation:")):
            operation_id = _operation_id(row)
            if operation_id:
                await repo.enqueue_purge_target(
                    external_memory_id=f"operation:{operation_id}",
                    provider_instance_id=instance_id,
                )

    async def invalidate_active_revoked_sources(self, *, limit: int = 100) -> int:
        """Invalidate confirmed memories whose canonical source is gone or changed.

        Unlike :meth:`invalidate_revoked_sources` (which only covers
        ``pending_confirmation`` proposals), this covers ``active`` and
        ``archived`` rows that were already confirmed. A deleted or redacted
        source must not leave derived content behind.
        """
        now = datetime.now(UTC)
        invalidated = 0
        async with self.sessions() as db, db.begin():
            rows = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(
                            MemoryRegistry.status.in_({"active", "archived"}),
                            MemoryRegistry.provenance_json.is_not(None),
                        )
                        .order_by(MemoryRegistry.updated_at, MemoryRegistry.id)
                        .limit(min(max(1, limit), 200))
                        .with_for_update(skip_locked=True)
                    )
                ).all()
            )
            source_repo = MemorySourceRepository(db)
            index, entities = MemoryCandidateIndex(db), MemoryEntityIndex(db)
            repo = MemoryRegistryRepository(db)
            for row in rows:
                try:
                    provenance = json.loads(row.provenance_json or "{}")
                except (TypeError, ValueError):
                    continue
                checks = await self._source_checks(provenance)
                if not checks:
                    continue
                revoked = False
                for message_id, revision, source_kind, source_item_id in checks:
                    source = await source_repo.resolve_source(
                        user_id=row.user_id or "",
                        message_id=message_id,
                        project_id=row.project_id,
                        run_id=row.run_id,
                        agent_id=row.agent_id or "default",
                        source_kind=source_kind,
                        source_item_id=source_item_id,
                    )
                    if source is None or (revision and source.get("revision") != revision):
                        revoked = True
                        break
                if not revoked:
                    continue
                await self._enqueue_external_purge(row, repo)
                row.status = "delete_pending"
                row.redact_content_metadata()
                row.purge_after = now
                row.purge_attempts = 0
                await index.remove(row.id)
                await entities.remove(row.id)
                invalidated += 1
        return invalidated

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
                    (row.id, row.external_memory_id, row.provider_instance_id, row.purge_attempts)
                )
        purged = 0
        for target_id, external_id, instance_id, attempt in leases:
            if external_id.startswith("operation:"):
                if attempt <= 1:
                    logger.warning("Memory provider operation requires operator reconciliation")
                async with self.sessions() as db, db.begin():
                    row = await db.get(MemoryProviderPurgeTarget, target_id, with_for_update=True)
                    if row and row.purge_attempts == attempt:
                        row.purge_after = datetime.now(UTC) + timedelta(
                            seconds=min(60 * 2 ** min(attempt, 6), 3600)
                        )
                continue
            try:
                await self._delete_remote(external_id, instance_id)
                async with self.sessions() as db, db.begin():
                    result = await db.execute(
                        delete(MemoryProviderPurgeTarget)
                        .where(
                            MemoryProviderPurgeTarget.id == target_id,
                            MemoryProviderPurgeTarget.purge_attempts == attempt,
                        )
                        .returning(MemoryProviderPurgeTarget.id)
                    )
                    purged += len(result.scalars().all())
            except Exception:
                memory_purge_failed.inc()
                logger.warning("Detached memory provider purge failed; retry scheduled")
                async with self.sessions() as db, db.begin():
                    row = await db.get(MemoryProviderPurgeTarget, target_id, with_for_update=True)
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
        local_only = external_id.startswith(("proposal:", "operation:"))
        if not native and not local_only:
            # Remote deletion is routed only to the provider instance that
            # originally stored the record. Missing/unknown identity fails closed.
            await self._delete_remote(external_id, instance_id)
        async with self.sessions() as db, db.begin():
            row = await db.scalar(
                select(MemoryRegistry).where(MemoryRegistry.id == row_id).with_for_update()
            )
            if row is None or row.status != "delete_pending" or row.purge_attempts != attempt:
                return False
            if native:
                # Native deletion is local table cleanup; no embedding provider
                # or model call is required regardless of the current mode.
                await delete_native_registry_rows(db, row_id)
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
