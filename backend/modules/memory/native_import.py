"""Explicit, checkpointed Mem0-to-native import with per-row rollback."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.core.processing_policy import provider_is_remote
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.models import MemoryRegistry, NativeMemoryImport
from backend.modules.memory.provider import Mem0Client
from backend.modules.memory.vector_store import (
    IMPORTABLE_STATUSES,
    NATIVE_PREFIX,
    NativeMemoryProvider,
)


@dataclass(frozen=True, slots=True)
class ImportReport:
    checked: int = 0
    ready: int = 0
    missing: int = 0
    mismatched: int = 0
    imported: int = 0


class NativeMemoryImporter:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        config: MemoryConfig,
    ) -> None:
        if config.provider_kind != "postgres":
            raise ValueError("Import requires MEMORY_PROVIDER=postgres")
        if config.mem0_mode not in {"hosted", "self_hosted", "oss"}:
            raise ValueError("Import requires the original MEM0_MODE and credentials")
        self.sessions = sessions
        self.config = config
        self.source = Mem0Client(replace(config, provider=""))

    async def _legacy_ids(self) -> AsyncIterator[str]:
        after = ""
        while True:
            async with self.sessions() as db:
                ids = list(
                    (
                        await db.scalars(
                            select(MemoryRegistry.id)
                            .where(
                                MemoryRegistry.status.in_(IMPORTABLE_STATUSES),
                                ~MemoryRegistry.external_memory_id.startswith(NATIVE_PREFIX),
                                MemoryRegistry.id > after,
                            )
                            .order_by(MemoryRegistry.id)
                            .limit(200)
                        )
                    ).all()
                )
            if not ids:
                return
            for row_id in ids:
                yield row_id
            after = ids[-1]

    async def _source_content(self, row: MemoryRegistry) -> str | None:
        item = await self.source.get(row.external_memory_id)
        if item is None or item.id != row.external_memory_id:
            return None
        return item.content

    async def run(self, *, apply: bool = False) -> ImportReport:
        if apply:
            # A local embedding model avoids uploading historical text during
            # an administrative import. Remote imports need a separate policy review.
            async with self.sessions() as db:
                native = NativeMemoryProvider(db, self.config)
                if provider_is_remote(native.spec.provider):
                    raise ValueError("Import requires a local embedding provider")
        checked = ready = missing = mismatched = imported = 0
        async for row_id in self._legacy_ids():
            async with self.sessions() as db:
                row = await db.get(MemoryRegistry, row_id)
                if row is None:
                    continue
                original_id, version, expected_hash = (
                    row.external_memory_id,
                    row.version,
                    row.content_hash,
                )
                status = row.status
            checked += 1
            content = await self._source_content(row)
            if content is None:
                missing += 1
                continue
            if not expected_hash or memory_content_hash(content) != expected_hash:
                mismatched += 1
                continue
            ready += 1
            if not apply:
                continue
            async with self.sessions() as db:
                native = NativeMemoryProvider(db, self.config)
                vector = await native.prepare_embedding(content) if status == "active" else None
                async with db.begin():
                    locked = await db.scalar(
                        select(MemoryRegistry).where(MemoryRegistry.id == row_id).with_for_update()
                    )
                    if (
                        locked is None
                        or locked.external_memory_id != original_id
                        or locked.version != version
                        or locked.content_hash != expected_hash
                        or locked.status != status
                    ):
                        raise RuntimeError("Memory changed during import; checkpoint halted")
                    locked.external_memory_id = f"{NATIVE_PREFIX}{locked.id}"
                    provenance = json.loads(locked.provenance_json or "{}")
                    await native.persist(
                        locked,
                        content,
                        vector,
                        identity=provenance.get("canonical_identity")
                        if isinstance(provenance, dict)
                        else None,
                    )
                    db.add(
                        NativeMemoryImport(
                            registry_id=locked.id,
                            original_external_id=original_id,
                            original_provider_id=self.source.instance_id,
                            content_hash=expected_hash,
                            version=version,
                        )
                    )
                imported += 1
        return ImportReport(checked, ready, missing, mismatched, imported)

    async def rollback(self) -> int:
        """Restore original provider IDs only while version/hash are unchanged."""
        count = 0
        async with self.sessions() as db:
            mappings = list((await db.scalars(select(NativeMemoryImport))).all())
        for mapping in mappings:
            if mapping.original_provider_id != self.source.instance_id:
                raise RuntimeError("Original memory provider differs; rollback halted")
            source_item = await self.source.get(mapping.original_external_id)
            if (
                source_item is None
                or source_item.id != mapping.original_external_id
                or memory_content_hash(source_item.content) != mapping.content_hash
            ):
                raise RuntimeError("Original provider content unavailable; rollback halted")
            async with self.sessions() as db:
                async with db.begin():
                    row = await db.scalar(
                        select(MemoryRegistry)
                        .where(MemoryRegistry.id == mapping.registry_id)
                        .with_for_update()
                    )
                    if (
                        row is None
                        or row.external_memory_id != f"{NATIVE_PREFIX}{mapping.registry_id}"
                        or row.version != mapping.version
                        or row.content_hash != mapping.content_hash
                    ):
                        raise RuntimeError("Native memory changed; rollback halted")
                    native = NativeMemoryProvider(db, self.config)
                    await native.delete(row.external_memory_id)
                    row.external_memory_id = mapping.original_external_id
                    await db.execute(
                        delete(NativeMemoryImport).where(
                            NativeMemoryImport.registry_id == mapping.registry_id
                        )
                    )
                count += 1
        return count
