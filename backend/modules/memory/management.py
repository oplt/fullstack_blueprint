"""Owner management is distinct from active-only prompt retrieval."""

import json
from datetime import UTC, datetime

from fastapi import HTTPException

from backend.modules.memory.candidate_index import MemoryCandidateIndex
from backend.modules.memory.domain import (
    EXPIRABLE_STATUSES,
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryOperation,
    MemoryType,
)
from backend.modules.memory.entity_index import MemoryEntityIndex
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.management_repository import MemoryManagementRepository
from backend.modules.memory.metadata import hydrate_record
from backend.modules.memory.search import provider_read
from backend.modules.memory.vector_store import NATIVE_PREFIX


def expired(value) -> bool:
    return bool(
        value and (value if value.tzinfo else value.replace(tzinfo=UTC)) <= datetime.now(UTC)
    )


def record_status(row) -> str:
    if row.status in EXPIRABLE_STATUSES and expired(row.expires_at):
        return "expired"
    if row.status == "pending_confirmation" and expired(getattr(row, "review_expires_at", None)):
        return "expired"
    return row.status


def _operation_id(row) -> str | None:
    external_id = row.external_memory_id or ""
    if external_id.startswith("operation:"):
        return external_id.removeprefix("operation:")
    try:
        provenance = json.loads(row.provenance_json or "{}")
    except (ValueError, TypeError):
        provenance = {}
    operation_id = provenance.get("operation_id") if isinstance(provenance, dict) else None
    return str(operation_id) if operation_id else None


class MemoryManagement:
    def __init__(self, service):
        self.service = service
        self.repo = MemoryManagementRepository(service.db)

    async def owned(self, user_id: str, memory_id: str):
        row = await self.service.registry_repo.get_by_external_id(memory_id)
        if row is None or row.user_id != user_id:
            raise HTTPException(status_code=404, detail="Memory not found")
        if row.project_id:
            allowed = await self.service.project_access.filter_accessible_project_ids(
                user_id, {row.project_id}
            )
            if row.project_id not in allowed:
                raise HTTPException(status_code=404, detail="Memory not found")
        return row

    async def record(self, row) -> MemoryItem:
        status = record_status(row)
        content = None
        hidden = {"expired", "deleted", "rejected", "delete_pending", "quarantined"}
        external_id = getattr(row, "external_memory_id", "") or ""
        current_instance = getattr(getattr(self.service, "mem0", None), "instance_id", None)
        remote_unavailable = not external_id.startswith(
            (NATIVE_PREFIX, "proposal:", "operation:")
        ) and (not current_instance or row.provider_instance_id != current_instance)
        if status not in hidden and row.consent_status != "withdrawn":
            content = getattr(row, "proposal_content", None)
            if content is None and not remote_unavailable:
                try:
                    self.service._enforce_memory_policy()
                    item = await provider_read(
                        lambda: self.service.mem0.get(row.external_memory_id), self.service.config
                    )
                    content = item.content if item and item.id == row.external_memory_id else None
                except Exception:
                    content = None
        if (
            content is not None
            and row.content_hash
            and memory_content_hash(content) != row.content_hash
        ):
            await self.service.registry_repo.quarantine(row.external_memory_id)
            content, status = None, "quarantined"
        item = hydrate_record(
            row,
            MemoryItem(
                id=f"registry:{row.id}",
                content=content or "",
                metadata=MemoryMetadata(
                    memory_level=MemoryLevel.USER,
                    memory_type=MemoryType.FACT,
                    user_id=row.user_id,
                    agent_id=row.agent_id or "",
                ),
            ),
        )
        item.status, item.content_available = status, content is not None
        if status in hidden or row.consent_status == "withdrawn":
            item.metadata.entities = []
            item.metadata.source_ref = None
            item.metadata.provenance = {}
        item.metadata.provenance["status"] = status
        if remote_unavailable:
            item.metadata.provenance["content_status"] = "provider_unavailable"
        return item

    async def records(self, user_id: str, rows) -> list[MemoryItem]:
        # Provider reads and hash/quarantine work share the caller's session;
        # keep them serial so one page cannot race DB state or queue timeouts.
        allowed = await self.service.project_access.filter_accessible_project_ids(
            user_id, {row.project_id for row in rows if row.project_id}
        )
        rows = [
            row
            for row in rows
            if row.user_id == user_id and (not row.project_id or row.project_id in allowed)
        ]
        return [await self.record(row) for row in rows]

    async def page(self, *, user_id: str, limit=None, offset=0, **filters):
        rows, total = await self.repo.page(
            user_id,
            limit=min(limit or self.service.config.default_limit, 200),
            offset=offset,
            **filters,
        )
        return await self.records(user_id, rows), total

    async def forget_proposal(self, row, reason: str):
        external_id = row.external_memory_id or ""
        target_id = None
        if external_id and not external_id.startswith(("proposal:", "operation:", "native:")):
            target_id = external_id
        else:
            operation_id = _operation_id(row)
            if operation_id:
                # No exact remote ID was adopted yet. Keep the operation marker
                # for explicit operator reconciliation; never delete by guess.
                target_id = f"operation:{operation_id}"
        if target_id:
            await self.service.registry_repo.enqueue_purge_target(
                external_memory_id=target_id,
                provider_instance_id=row.provider_instance_id,
            )
        changed = await self.repo.transition(
            row.id,
            row.user_id,
            row.version,
            row.status,
            commit=False,
            status="deleted",
            version=row.version + 1,
            proposal_content=None,
            provenance_json=None,
            entities_json="[]",
            content_hash=None,
            occurred_at=None,
            last_confirmed_at=None,
            review_expires_at=None,
            deleted_at=datetime.now(UTC),
        )
        if not changed:
            raise HTTPException(status_code=409, detail="Memory changed; refresh before deletion")
        row.redact_content_metadata()
        row.review_expires_at = None
        row.deleted_at = datetime.now(UTC)
        await MemoryCandidateIndex(self.service.db).remove(row.id)
        await MemoryEntityIndex(self.service.db).remove(row.id)
        if self.service.config.audit_enabled:
            await self.service.audit_repo.log_operation(
                user_id=row.user_id,
                agent_id=row.agent_id,
                run_id=row.run_id,
                project_id=row.project_id,
                operation=MemoryOperation.FORGET,
                external_memory_id=row.external_memory_id,
                memory_level=row.memory_level,
                memory_type=row.memory_type,
                metadata={"reason_provided": bool(reason)},
                source_ref=None,
            )
        await self.service.db.commit()
        await self.service.db.refresh(row)

    async def export_rows(self, user_id: str):
        cutoff, after = datetime.now(UTC), None
        while True:
            rows = await self.repo.export_batch(user_id, cutoff, after)
            if not rows:
                return
            for record in await self.records(user_id, rows):
                yield record
            after = (rows[-1].created_at, rows[-1].id)
