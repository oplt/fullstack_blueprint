"""Explicit, resumable embedding repair for the PostgreSQL memory provider."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.processing_policy import provider_is_remote
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.models import (
    MemoryRegistry,
    NativeMemoryContent,
    NativeMemoryEmbedding,
)
from backend.modules.memory.vector_store import NATIVE_PREFIX, NativeMemoryProvider


@dataclass(frozen=True, slots=True)
class ReindexReport:
    checked: int = 0
    ready: int = 0
    indexed: int = 0


class NativeMemoryReindexer:
    def __init__(self, sessions: Callable[[], AsyncSession], config: MemoryConfig):
        if config.provider_kind != "postgres":
            raise ValueError("Reindex requires MEMORY_PROVIDER=postgres")
        self.sessions = sessions
        self.config = config

    async def run(  # noqa: C901
        self, *, apply: bool = False, limit: int | None = None, missing_only: bool = False
    ) -> ReindexReport:
        async with self.sessions() as db:
            provider = NativeMemoryProvider(db, self.config)
            if apply and provider_is_remote(provider.spec.provider):
                raise ValueError("Reindex requires a local embedding provider")
            identity, dimensions = provider.embedding_identity, provider.spec.dimensions

        checked = ready = indexed = 0
        after = ""
        while True:
            if limit is not None and checked >= limit:
                break
            async with self.sessions() as db:
                query = (
                    select(
                        MemoryRegistry.id,
                        MemoryRegistry.version,
                        MemoryRegistry.content_hash,
                        NativeMemoryContent.content,
                    )
                    .join(
                        NativeMemoryContent,
                        NativeMemoryContent.registry_id == MemoryRegistry.id,
                    )
                    .where(
                        MemoryRegistry.id > after,
                        MemoryRegistry.status == "active",
                        MemoryRegistry.external_memory_id.startswith(NATIVE_PREFIX),
                    )
                    .order_by(MemoryRegistry.id)
                    .limit(min(100, max(1, limit - checked)) if limit else 100)
                )
                if missing_only:
                    query = query.outerjoin(
                        NativeMemoryEmbedding,
                        and_(
                            NativeMemoryEmbedding.registry_id == MemoryRegistry.id,
                            NativeMemoryEmbedding.version == MemoryRegistry.version,
                            NativeMemoryEmbedding.embedding_identity == identity,
                            NativeMemoryEmbedding.content_hash == MemoryRegistry.content_hash,
                            NativeMemoryEmbedding.dimensions == dimensions,
                        ),
                    ).where(
                        NativeMemoryEmbedding.registry_id.is_(None),
                        MemoryRegistry.consent_status != "withdrawn",
                        or_(
                            MemoryRegistry.expires_at.is_(None),
                            MemoryRegistry.expires_at > datetime.now(UTC),
                        ),
                    )
                    if self.config.consent_required:
                        query = query.where(MemoryRegistry.consent_status == "explicit")
                rows = (await db.execute(query)).all()
            if not rows:
                break
            for row_id, version, content_hash, content in rows:
                checked += 1
                after = row_id
                if content_hash is None or content_hash != memory_content_hash(content):
                    raise RuntimeError("Native memory hash mismatch; reindex halted")
                async with self.sessions() as db:
                    existing = await db.get(NativeMemoryEmbedding, (row_id, version, identity))
                if (
                    existing
                    and existing.content_hash == content_hash
                    and existing.dimensions == dimensions
                ):
                    continue
                ready += 1
                if not apply:
                    continue
                indexed += await self._index_one(
                    row_id, version, content_hash, content, identity, dimensions
                )
        return ReindexReport(checked, ready, indexed)

    async def _index_one(
        self,
        row_id: str,
        version: int,
        content_hash: str,
        content: str,
        identity: str,
        dimensions: int,
    ) -> int:
        async with self.sessions() as db:
            provider = NativeMemoryProvider(db, self.config)
            vector = await provider.prepare_embedding(content)
        async with self.sessions() as db, db.begin():
            locked = await db.scalar(
                select(MemoryRegistry).where(MemoryRegistry.id == row_id).with_for_update()
            )
            if locked is None:
                raise RuntimeError("Memory changed during reindex; rerun dry-run")
            consent_allowed = locked.consent_status != "withdrawn" and (
                not self.config.consent_required or locked.consent_status == "explicit"
            )
            if (
                locked.status != "active"
                or locked.version != version
                or locked.content_hash != content_hash
                or locked.external_memory_id != f"{NATIVE_PREFIX}{row_id}"
                or not consent_allowed
                or (locked.expires_at is not None and locked.expires_at <= datetime.now(UTC))
            ):
                raise RuntimeError("Memory changed during reindex; rerun dry-run")
            current_content = await db.get(NativeMemoryContent, row_id)
            if current_content is None or current_content.content != content:
                raise RuntimeError("Memory content changed during reindex")
            existing = await db.get(NativeMemoryEmbedding, (row_id, version, identity))
            if existing is None:
                db.add(
                    NativeMemoryEmbedding(
                        registry_id=row_id,
                        version=version,
                        embedding_identity=identity,
                        dimensions=dimensions,
                        embedding=vector,
                        content_hash=content_hash,
                    )
                )
                return 1
            if existing.content_hash != content_hash or existing.dimensions != dimensions:
                raise RuntimeError("Conflicting embedding identity; reindex halted")
        return 0
