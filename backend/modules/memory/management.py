"""Owner management is distinct from active-only prompt retrieval."""

import asyncio
from datetime import UTC, datetime

from fastapi import HTTPException

from backend.modules.memory.domain import (
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryOperation,
    MemoryType,
)
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.management_repository import MemoryManagementRepository
from backend.modules.memory.metadata import hydrate_record
from backend.modules.memory.search import provider_read


def expired(value) -> bool:
    return bool(
        value and (value if value.tzinfo else value.replace(tzinfo=UTC)) <= datetime.now(UTC)
    )


def record_status(row) -> str:
    if row.status in {"active", "pending_confirmation", "corrected", "superseded"} and expired(
        row.expires_at
    ):
        return "expired"
    if row.status == "pending_confirmation" and expired(getattr(row, "review_expires_at", None)):
        return "expired"
    return row.status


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
        if status not in hidden:
            content = getattr(row, "proposal_content", None)
            if content is None:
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
        item.metadata.provenance["status"] = status
        return item

    async def records(self, user_id: str, rows) -> list[MemoryItem]:
        # DB authorization is serial; only independent provider reads fan out.
        allowed = await self.service.project_access.filter_accessible_project_ids(
            user_id, {row.project_id for row in rows if row.project_id}
        )
        rows = [
            row
            for row in rows
            if row.user_id == user_id and (not row.project_id or row.project_id in allowed)
        ]
        records = []
        batch_size = (
            1
            if getattr(self.service.mem0, "is_native", False)
            else max(1, self.service.config.max_concurrency)
        )
        # Queue bounded batches so a page does not exhaust read timeouts merely
        # waiting behind its own provider calls.
        for offset in range(0, len(rows), batch_size):
            records.extend(
                await asyncio.gather(
                    *[self.record(row) for row in rows[offset : offset + batch_size]]
                )
            )
        return records

    async def page(self, *, user_id: str, limit=None, offset=0, **filters):
        rows, total = await self.repo.page(
            user_id,
            limit=min(limit or self.service.config.default_limit, 200),
            offset=offset,
            **filters,
        )
        return await self.records(user_id, rows), total

    async def forget_proposal(self, row, reason: str):
        if row.status in {"confirming", "approval_uncertain"}:
            raise HTTPException(
                status_code=409, detail="Approval requires reconciliation before deletion"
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
            deleted_at=datetime.now(UTC),
        )
        if not changed:
            raise HTTPException(status_code=409, detail="Memory changed; refresh before deletion")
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
                metadata={"reason": reason},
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
