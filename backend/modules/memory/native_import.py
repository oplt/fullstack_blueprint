"""Explicit, chain-atomic Mem0-to-native import with reversible checkpoints."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, replace

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.processing_policy import provider_is_remote
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.models import MemoryRegistry, NativeMemoryImport
from backend.modules.memory.provider import Mem0Client
from backend.modules.memory.vector_store import (
    IMPORTABLE_STATUSES,
    NATIVE_PREFIX,
    NativeMemoryProvider,
    delete_native_registry_rows,
)

_PROVENANCE_ID_KEYS = (
    "source_ref",
    "origin_ref",
    "supersedes_external_id",
    "replacement_id",
    "memory_id",
)


class _BrokenChain(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ImportReport:
    checked: int = 0
    ready: int = 0
    missing: int = 0
    mismatched: int = 0
    broken: int = 0
    imported: int = 0


@dataclass(frozen=True, slots=True)
class _ChainPreview:
    id: str
    original_external_id: str
    version: int
    status: str
    content_hash: str | None
    provider_instance_id: str
    content: str
    user_id: str | None
    agent_id: str | None
    run_id: str | None
    project_id: str | None
    memory_level: str
    scope: str | None
    consent_status: str
    supersedes_external_id: str | None
    corrected_by_external_id: str | None


def _remap_provenance(value: str | None, mapping: dict[str, str]) -> str | None:
    if not value:
        return value
    try:
        payload = json.loads(value)
    except (ValueError, TypeError):
        return value
    if not isinstance(payload, dict):
        return value
    for key in _PROVENANCE_ID_KEYS:
        if isinstance(payload.get(key), str) and payload[key] in mapping:
            payload[key] = mapping[payload[key]]
    return json.dumps(payload, ensure_ascii=True)


def _canonical_identity(value: str | None) -> dict | None:
    try:
        payload = json.loads(value or "{}")
    except (ValueError, TypeError):
        return None
    identity = payload.get("canonical_identity") if isinstance(payload, dict) else None
    return identity if isinstance(identity, dict) else None


class NativeMemoryImporter:
    def __init__(
        self,
        sessions: Callable[[], AsyncSession],
        config: MemoryConfig,
    ) -> None:
        if config.provider_kind != "postgres":
            raise ValueError("Import requires MEMORY_PROVIDER=postgres")
        if config.mem0_mode not in {"hosted", "self_hosted", "oss"}:
            raise ValueError("Import requires the original MEM0_MODE and credentials")
        self.sessions = sessions
        self.config = config
        self.source = Mem0Client(replace(config, provider=""))

    async def _legacy_rows_batch(self, after: str | None) -> list[MemoryRegistry]:
        async with self.sessions() as db:
            stmt = select(MemoryRegistry).where(
                MemoryRegistry.status.in_(IMPORTABLE_STATUSES),
                ~MemoryRegistry.external_memory_id.startswith(NATIVE_PREFIX),
            )
            if after is not None:
                stmt = stmt.where(MemoryRegistry.id > after)
            stmt = stmt.order_by(MemoryRegistry.id).limit(200)
            return list((await db.scalars(stmt)).all())

    @staticmethod
    def _same_scope(left: MemoryRegistry, right: MemoryRegistry) -> bool:
        return (
            left.user_id == right.user_id
            and left.agent_id == right.agent_id
            and left.run_id == right.run_id
            and left.project_id == right.project_id
            and left.memory_level == right.memory_level
            and left.scope == right.scope
        )

    async def _one(self, db: AsyncSession, stmt) -> MemoryRegistry | None:
        rows = list((await db.scalars(stmt.limit(2))).all())
        if len(rows) > 1:
            raise _BrokenChain("Multiple version successors")
        return rows[0] if rows else None

    async def _chain_for(self, db: AsyncSession, row: MemoryRegistry) -> list[MemoryRegistry]:
        current = row
        seen = {row.id}
        while current.supersedes_external_id:
            previous = await self._one(
                db,
                select(MemoryRegistry).where(
                    MemoryRegistry.external_memory_id == current.supersedes_external_id
                ),
            )
            if (
                previous is None
                or previous.id in seen
                or previous.status not in IMPORTABLE_STATUSES
                or previous.external_memory_id.startswith(NATIVE_PREFIX)
                or not self._same_scope(previous, row)
                or previous.version + 1 != current.version
                or previous.corrected_by_external_id != current.external_memory_id
            ):
                raise _BrokenChain("Missing or invalid predecessor")
            seen.add(previous.id)
            current = previous

        if current.version != 1:
            raise _BrokenChain("Version chain has no root")

        chain = [current]
        seen = {current.id}
        while True:
            successor = await self._one(
                db,
                select(MemoryRegistry).where(
                    MemoryRegistry.supersedes_external_id == current.external_memory_id
                ),
            )
            if successor is None:
                if current.corrected_by_external_id is not None:
                    raise _BrokenChain("Missing successor")
                break
            if (
                successor.id in seen
                or successor.status not in IMPORTABLE_STATUSES
                or successor.external_memory_id.startswith(NATIVE_PREFIX)
                or not self._same_scope(successor, row)
                or successor.version != current.version + 1
                or current.corrected_by_external_id != successor.external_memory_id
            ):
                raise _BrokenChain("Invalid successor")
            chain.append(successor)
            seen.add(successor.id)
            current = successor
        return chain

    async def _source_content(self, row: MemoryRegistry) -> str | None:
        if row.provider_instance_id != self.source.instance_id:
            return None
        item = await self.source.get(row.external_memory_id)
        if item is None or item.id != row.external_memory_id:
            return None
        return item.content

    async def _preview_chain(
        self, chain: list[MemoryRegistry]
    ) -> tuple[list[_ChainPreview] | None, int, int]:
        previews: list[_ChainPreview] = []
        missing = mismatched = 0
        invalid = False
        for row in chain:
            if row.consent_status == "withdrawn":
                mismatched += 1
                invalid = True
                continue
            if (
                row.provider_instance_id is None
                or row.provider_instance_id != self.source.instance_id
            ):
                mismatched += 1
                invalid = True
                continue
            content = await self._source_content(row)
            if content is None:
                missing += 1
                invalid = True
                continue
            if not row.content_hash or memory_content_hash(content) != row.content_hash:
                mismatched += 1
                invalid = True
                continue
            previews.append(
                _ChainPreview(
                    id=row.id,
                    original_external_id=row.external_memory_id,
                    version=row.version,
                    status=row.status,
                    content_hash=row.content_hash,
                    provider_instance_id=row.provider_instance_id,
                    content=content,
                    user_id=row.user_id,
                    agent_id=row.agent_id,
                    run_id=row.run_id,
                    project_id=row.project_id,
                    memory_level=row.memory_level,
                    scope=row.scope,
                    consent_status=row.consent_status,
                    supersedes_external_id=row.supersedes_external_id,
                    corrected_by_external_id=row.corrected_by_external_id,
                )
            )
        return (None if invalid else previews), missing, mismatched

    async def _import_chain(self, db: AsyncSession, previews: list[_ChainPreview]) -> int:
        ids = [preview.id for preview in previews]
        old_to_new = {
            preview.original_external_id: f"{NATIVE_PREFIX}{preview.id}" for preview in previews
        }
        native = NativeMemoryProvider(db, self.config)
        vectors = {
            preview.id: (
                await native.prepare_embedding(preview.content)
                if preview.status == "active"
                else None
            )
            for preview in previews
        }
        async with db.begin():
            locked = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(MemoryRegistry.id.in_(ids))
                        .order_by(MemoryRegistry.id)
                        .with_for_update()
                    )
                ).all()
            )
            by_id = {row.id: row for row in locked}
            if len(by_id) != len(ids):
                raise RuntimeError("Memory changed during import; checkpoint halted")
            for preview in previews:
                row = by_id[preview.id]
                if any(
                    (
                        row.external_memory_id != preview.original_external_id,
                        row.version != preview.version,
                        row.content_hash != preview.content_hash,
                        row.status != preview.status,
                        row.provider_instance_id != preview.provider_instance_id,
                        row.user_id != preview.user_id,
                        row.agent_id != preview.agent_id,
                        row.run_id != preview.run_id,
                        row.project_id != preview.project_id,
                        row.memory_level != preview.memory_level,
                        row.scope != preview.scope,
                        row.consent_status != preview.consent_status,
                        row.supersedes_external_id != preview.supersedes_external_id,
                        row.corrected_by_external_id != preview.corrected_by_external_id,
                    )
                ):
                    raise RuntimeError("Memory changed during import; checkpoint halted")
                if (
                    row.supersedes_external_id is not None
                    and row.supersedes_external_id not in old_to_new
                ):
                    raise RuntimeError("Broken predecessor link; import halted")
                if (
                    row.corrected_by_external_id is not None
                    and row.corrected_by_external_id not in old_to_new
                ):
                    raise RuntimeError("Broken successor link; import halted")
            for preview in previews:
                row = by_id[preview.id]
                identity = _canonical_identity(row.provenance_json)
                row.external_memory_id = old_to_new[preview.original_external_id]
                row.provider_instance_id = None
                if row.supersedes_external_id is not None:
                    row.supersedes_external_id = old_to_new[row.supersedes_external_id]
                if row.corrected_by_external_id is not None:
                    row.corrected_by_external_id = old_to_new[row.corrected_by_external_id]
                row.provenance_json = _remap_provenance(row.provenance_json, old_to_new)
                await native.persist(row, preview.content, vectors[preview.id], identity=identity)
                if await db.get(NativeMemoryImport, row.id) is not None:
                    raise RuntimeError("Import mapping already exists")
                db.add(
                    NativeMemoryImport(
                        registry_id=row.id,
                        original_external_id=preview.original_external_id,
                        original_provider_id=preview.provider_instance_id,
                        content_hash=preview.content_hash or "",
                        version=preview.version,
                    )
                )
        return len(previews)

    async def run(self, *, apply: bool = False) -> ImportReport:  # noqa: C901
        if apply:
            # A local embedding model avoids uploading historical text during
            # an administrative import. Remote imports need separate policy review.
            async with self.sessions() as db:
                native = NativeMemoryProvider(db, self.config)
                if provider_is_remote(native.spec.provider):
                    raise ValueError("Import requires a local embedding provider")
        checked = ready = missing = mismatched = broken = imported = 0
        visited: set[str] = set()
        after: str | None = None
        while True:
            rows = await self._legacy_rows_batch(after)
            if not rows:
                break
            after = rows[-1].id
            for row in rows:
                if row.id in visited:
                    continue
                async with self.sessions() as db:
                    fresh = await db.get(MemoryRegistry, row.id)
                    if fresh is None or fresh.external_memory_id.startswith(NATIVE_PREFIX):
                        visited.add(row.id)
                        continue
                    try:
                        chain = await self._chain_for(db, fresh)
                    except _BrokenChain:
                        visited.add(row.id)
                        checked += 1
                        broken += 1
                        continue
                visited.update(item.id for item in chain)
                checked += len(chain)
                previews, chain_missing, chain_mismatched = await self._preview_chain(chain)
                missing += chain_missing
                mismatched += chain_mismatched
                if previews is None:
                    continue
                ready += len(previews)
                if not apply:
                    continue
                async with self.sessions() as db:
                    imported += await self._import_chain(db, previews)
        return ImportReport(checked, ready, missing, mismatched, broken, imported)

    async def rollback(self) -> int:  # noqa: C901, PLR0912 - chain validation
        """Restore complete unchanged chains, including links and provider identity."""
        async with self.sessions() as db:
            mappings = list((await db.scalars(select(NativeMemoryImport))).all())
            ids = [mapping.registry_id for mapping in mappings]
            rows = (
                list(
                    (
                        await db.scalars(select(MemoryRegistry).where(MemoryRegistry.id.in_(ids)))
                    ).all()
                )
                if ids
                else []
            )
        by_id = {row.id: row for row in rows}
        if len(by_id) != len(ids):
            raise RuntimeError("Imported memory is missing; rollback halted")
        originals = {
            f"{NATIVE_PREFIX}{mapping.registry_id}": mapping.original_external_id
            for mapping in mappings
        }
        for mapping in mappings:
            if mapping.original_provider_id != self.source.instance_id:
                raise RuntimeError("Original memory provider differs; rollback halted")
            item = await self.source.get(mapping.original_external_id)
            if (
                item is None
                or item.id != mapping.original_external_id
                or memory_content_hash(item.content) != mapping.content_hash
            ):
                raise RuntimeError("Original provider content unavailable; rollback halted")
            row = by_id[mapping.registry_id]
            if (
                row.external_memory_id != f"{NATIVE_PREFIX}{mapping.registry_id}"
                or row.version != mapping.version
                or row.content_hash != mapping.content_hash
                or row.status not in IMPORTABLE_STATUSES
                or row.provider_instance_id is not None
                or row.consent_status == "withdrawn"
                or row.updated_at > mapping.imported_at
            ):
                raise RuntimeError("Native memory changed; rollback halted")
            if (
                row.supersedes_external_id is not None
                and row.supersedes_external_id not in originals
            ):
                raise RuntimeError("Version chain is incomplete; rollback halted")
            if (
                row.corrected_by_external_id is not None
                and row.corrected_by_external_id not in originals
            ):
                raise RuntimeError("Version chain is incomplete; rollback halted")

        async with self.sessions() as db, db.begin():
            locked_mappings = list(
                (
                    await db.scalars(
                        select(NativeMemoryImport)
                        .where(NativeMemoryImport.registry_id.in_(ids))
                        .order_by(NativeMemoryImport.registry_id)
                        .with_for_update()
                    )
                ).all()
            )
            if len(locked_mappings) != len(mappings):
                raise RuntimeError("Import checkpoint changed; rollback halted")
            locked_rows = list(
                (
                    await db.scalars(
                        select(MemoryRegistry)
                        .where(MemoryRegistry.id.in_(ids))
                        .order_by(MemoryRegistry.id)
                        .with_for_update()
                    )
                ).all()
            )
            if len(locked_rows) != len(ids):
                raise RuntimeError("Native memory changed; rollback halted")
            by_id = {row.id: row for row in locked_rows}
            for mapping in locked_mappings:
                row = by_id[mapping.registry_id]
                if (
                    row.external_memory_id != f"{NATIVE_PREFIX}{mapping.registry_id}"
                    or row.version != mapping.version
                    or row.content_hash != mapping.content_hash
                    or row.status not in IMPORTABLE_STATUSES
                    or row.provider_instance_id is not None
                    or row.consent_status == "withdrawn"
                    or row.updated_at > mapping.imported_at
                ):
                    raise RuntimeError("Native memory changed; rollback halted")
                await delete_native_registry_rows(db, row.id)
                row.external_memory_id = mapping.original_external_id
                row.provider_instance_id = mapping.original_provider_id
                if row.supersedes_external_id is not None:
                    row.supersedes_external_id = originals[row.supersedes_external_id]
                if row.corrected_by_external_id is not None:
                    row.corrected_by_external_id = originals[row.corrected_by_external_id]
                row.provenance_json = _remap_provenance(row.provenance_json, originals)
                mapping.purge_on_delete = False
            await db.flush()
            await db.execute(
                delete(NativeMemoryImport).where(NativeMemoryImport.registry_id.in_(ids))
            )
        return len(mappings)
