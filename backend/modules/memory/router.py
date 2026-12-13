import json
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.core.pagination import (
    PaginatedResponse,
    PaginationParams,
    paginated_response,
    pagination_params,
)
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemorySearchRequest, MemoryStatus
from backend.modules.memory.management import MemoryManagement
from backend.modules.memory.review import MemoryReview
from backend.modules.memory.schemas import (
    MemoryAuditLogResponse,
    MemoryConfirmationRequest,
    MemoryCorrectionRequest,
    MemoryDeleteAllRequest,
    MemoryDeleteAllResponse,
    MemoryForgetRequest,
    MemoryItemResponse,
    MemoryMetadataResponse,
    MemorySearchRequestBody,
    MemoryVersionResponse,
    MemoryWriteRequest,
    MemoryWriteResponse,
)
from backend.modules.memory.service import MemoryService

router = APIRouter()

_TRANSIENT_WRITE_REJECTIONS = frozenset(
    {
        "mem0_unavailable",
        "mem0_empty_response",
        "embedding_unavailable",
        "embedding_rejected",
        "native_write_failed",
        "remote_write_failed",
        "remote_write_uncertain",
        "memory_disabled",
        "memory_write_disabled",
    }
)
_CONFLICT_WRITE_REJECTIONS = frozenset(
    {"version_chain_changed", "consolidation_delete_requires_confirmation"}
)


def _raise_write_failure(result) -> None:
    """Expose transient/conflict failures without claiming a successful write."""
    if result.accepted:
        return
    reason = result.rejection_reason
    if reason in _TRANSIENT_WRITE_REJECTIONS:
        raise HTTPException(status_code=503, detail="Memory engine unavailable; retry later")
    if reason in _CONFLICT_WRITE_REJECTIONS:
        raise HTTPException(status_code=409, detail="Memory changed; refresh before retrying")


def _memory_to_response(item: MemoryItem) -> MemoryItemResponse:
    meta = item.metadata
    return MemoryItemResponse(
        id=item.id,
        content=item.content,
        metadata=MemoryMetadataResponse(
            memory_level=meta.memory_level,
            memory_type=meta.memory_type,
            user_id=meta.user_id,
            agent_id=meta.agent_id,
            run_id=meta.run_id,
            project_id=meta.project_id,
            source=meta.source.value,
            source_ref=meta.source_ref,
            confidence=meta.confidence,
            importance=meta.importance,
            entities=list(meta.entities),
            privacy=meta.privacy,
            scope=meta.scope.value if meta.scope else None,
            expires_at=meta.expires_at,
            valid_from=meta.valid_from,
            consent_status=meta.consent_status,
            provenance=meta.provenance,
            version=meta.version,
            created_at=meta.created_at,
            last_seen_at=meta.last_seen_at,
            last_confirmed_at=meta.last_confirmed_at,
            occurred_at=meta.occurred_at,
        ),
        score=item.score,
        score_kind=item.score_kind,
        ranking_score=item.ranking_score,
        relevance_score=item.relevance_score,
        fusion_score=item.fusion_score,
        channel_ranks=item.channel_ranks,
        created_at=item.created_at,
        updated_at=item.updated_at,
        registry_id=item.registry_id,
        status=MemoryStatus(item.status),
        content_available=item.content_available,
        superseded_by=item.superseded_by,
        review_expires_at=item.review_expires_at,
    )


def _require_memory_enabled() -> None:
    if not MemoryConfig.from_settings().enabled:
        raise HTTPException(status_code=503, detail="Memory service is disabled")


@router.get("", response_model=PaginatedResponse[MemoryItemResponse])
async def list_memories(  # noqa: PLR0913 - flat documented query filters
    *,
    memory_level: MemoryLevel | None = None,
    project_id: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    status: MemoryStatus | Literal["all"] = MemoryStatus.ACTIVE,
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    items, total = await service.list_user_memories(
        user_id=current_user.id,
        memory_level=memory_level,
        project_id=project_id,
        agent_id=agent_id,
        limit=pagination.limit,
        offset=pagination.offset,
        run_id=run_id,
        status=None if status == "all" else status,
    )
    return paginated_response(
        [_memory_to_response(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post(
    "/search",
    response_model=list[MemoryItemResponse],
    responses={
        200: {
            "headers": {
                "X-Memory-Search-Status": {
                    "description": "Whether all requested retrieval channels completed.",
                    "schema": {"type": "string", "enum": ["ok", "partial"]},
                }
            }
        }
    },
)
async def search_memories(
    payload: MemorySearchRequestBody,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    items = await service.recall(
        MemorySearchRequest(
            user_id=current_user.id,
            agent_id=payload.agent_id,
            query=payload.query,
            run_id=payload.run_id,
            project_id=payload.project_id,
            memory_levels=(payload.memory_levels if payload.memory_levels else None),
            limit=payload.limit,
        )
    )
    response.headers["X-Memory-Search-Status"] = service.last_search_status.value
    return [_memory_to_response(item) for item in items]


@router.get("/audit", response_model=PaginatedResponse[MemoryAuditLogResponse])
async def list_audit_logs(
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    logs, total = await service.audit_repo.list_for_user(
        current_user.id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return paginated_response(
        [MemoryAuditLogResponse.model_validate(log) for log in logs],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=MemoryWriteResponse, status_code=201)
async def create_memory(
    payload: MemoryWriteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    if not MemoryConfig.from_settings().write_enabled:
        raise HTTPException(status_code=503, detail="Memory writes are disabled")
    service = MemoryService(db)
    try:
        result = await service.remember(
            user_id=current_user.id,
            agent_id=payload.agent_id,
            content=payload.content,
            memory_level=payload.memory_level,
            memory_type=payload.memory_type,
            run_id=payload.run_id,
            project_id=payload.project_id,
            metadata=payload.metadata,
            source=payload.source,
            source_ref=payload.source_ref,
            confidence=payload.confidence,
            privacy=payload.privacy,
            consent_status=payload.consent_status,
            retention_days=payload.retention_days,
            valid_from=payload.valid_from,
            expires_at=payload.expires_at,
            occurred_at=payload.occurred_at,
        )
    except ValueError:
        raise HTTPException(
            status_code=422, detail="Invalid memory metadata or retention"
        ) from None
    if not result.accepted and result.rejection_reason == "mem0_unavailable":
        raise HTTPException(status_code=503, detail="Memory engine unavailable")
    _raise_write_failure(result)
    return MemoryWriteResponse(
        memory_id=result.memory_id,
        memory_level=result.memory_level,
        memory_type=result.memory_type,
        accepted=result.accepted,
        rejection_reason=result.rejection_reason,
        status=MemoryStatus(result.status) if result.accepted else MemoryStatus.REJECTED,
        registry_id=result.registry_id,
    )


@router.post("/{memory_id}/correct", response_model=MemoryWriteResponse)
async def correct_memory(
    memory_id: str,
    payload: MemoryCorrectionRequest,
    if_match: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    result = await service.correct(
        user_id=current_user.id,
        memory_id=memory_id,
        content=payload.content,
        reason=payload.reason,
        is_admin=current_user.is_admin,
        expected_version=_review_version(if_match) if if_match is not None else None,
    )
    if not result.accepted and result.rejection_reason == "mem0_unavailable":
        raise HTTPException(status_code=503, detail="Memory engine unavailable")
    _raise_write_failure(result)
    return MemoryWriteResponse(
        memory_id=result.memory_id,
        memory_level=result.memory_level,
        memory_type=result.memory_type,
        accepted=result.accepted,
        rejection_reason=result.rejection_reason,
        status=MemoryStatus(result.status) if result.accepted else MemoryStatus.REJECTED,
        registry_id=result.registry_id,
    )


@router.get(
    "/export",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/x-ndjson": {"schema": {"type": "string"}}}}},
)
async def export_memories(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    iterator = MemoryManagement(service).export_rows(current_user.id)
    try:
        first = await anext(iterator, None)
    except Exception:
        raise HTTPException(status_code=503, detail="Memory export unavailable") from None

    async def stream():
        count = unavailable = 0
        yield json.dumps({"kind": "manifest", "schema": "memory-export-v1"}) + "\n"
        interrupted = False
        try:
            if first is not None:
                count, unavailable = 1, int(not first.content_available)
                yield (
                    json.dumps(
                        {
                            "kind": "memory",
                            "record": _memory_to_response(first).model_dump(mode="json"),
                        }
                    )
                    + "\n"
                )
            async for item in iterator:
                count += 1
                unavailable += not item.content_available
                yield (
                    json.dumps(
                        {
                            "kind": "memory",
                            "record": _memory_to_response(item).model_dump(mode="json"),
                        }
                    )
                    + "\n"
                )
        except Exception:
            interrupted = True
        yield (
            json.dumps(
                {
                    "kind": "summary",
                    "status": "partial" if unavailable or interrupted else "ok",
                    "record_count": count,
                    "unavailable_count": unavailable,
                    "interrupted": interrupted,
                }
            )
            + "\n"
        )

    return StreamingResponse(
        stream(),
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": 'attachment; filename="memories.ndjson"',
            "Cache-Control": "no-store",
        },
    )


def _review_version(if_match: str | None) -> int:
    if if_match is None:
        raise HTTPException(status_code=428, detail="If-Match is required")
    try:
        version = int(if_match.strip('"'))
        if version < 1:
            raise ValueError
        return version
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid If-Match version") from None


@router.post("/{memory_id}/confirm", response_model=MemoryItemResponse)
async def confirm_memory(
    memory_id: str,
    payload: MemoryConfirmationRequest,
    if_match: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    item = await MemoryReview(MemoryService(db)).confirm(
        current_user.id, memory_id, _review_version(if_match), consent_status=payload.consent_status
    )
    return _memory_to_response(item)


@router.post("/{memory_id}/reject", response_model=MemoryItemResponse)
async def reject_memory(
    memory_id: str,
    if_match: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    item = await MemoryReview(MemoryService(db)).reject(
        current_user.id, memory_id, _review_version(if_match)
    )
    return _memory_to_response(item)


@router.post("/forget/{memory_id}", status_code=204)
async def forget_memory(
    memory_id: str,
    payload: MemoryForgetRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    await service.forget(
        user_id=current_user.id,
        memory_id=memory_id,
        reason=payload.reason,
        is_admin=current_user.is_admin,
    )


@router.post("/delete-all", response_model=MemoryDeleteAllResponse)
async def delete_all_memories(
    payload: MemoryDeleteAllRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    deleted = await service.forget_all(
        user_id=current_user.id,
        reason=payload.reason,
    )
    return MemoryDeleteAllResponse(deleted=deleted)


@router.get(
    "/{memory_id}/history",
    response_model=PaginatedResponse[MemoryAuditLogResponse],
)
async def get_memory_history(
    memory_id: str,
    pagination: PaginationParams = Depends(pagination_params),
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    logs, total = await service.get_memory_history(
        user_id=current_user.id,
        memory_id=memory_id,
        is_admin=current_user.is_admin,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return paginated_response(
        [MemoryAuditLogResponse.model_validate(log) for log in logs],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/{memory_id}/versions", response_model=list[MemoryVersionResponse])
async def get_memory_versions(
    memory_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    items = await MemoryService(db).get_memory_versions(
        user_id=current_user.id, memory_id=memory_id
    )
    versions = []
    for index, item in enumerate(items):
        previous_id = items[index + 1].registry_id if index + 1 < len(items) else None
        provenance = item.metadata.provenance
        evidence = provenance.get("evidence") if isinstance(provenance, dict) else None
        versions.append(
            MemoryVersionResponse(
                memory=_memory_to_response(item),
                previous_registry_id=previous_id,
                operation="update" if previous_id else "add",
                actor_user_id=item.metadata.user_id,
                reason=provenance.get("correction_reason")
                if isinstance(provenance, dict)
                else None,
                evidence=[entry for entry in evidence if isinstance(entry, dict)]
                if isinstance(evidence, list)
                else [],
                changed_at=item.created_at,
            )
        )
    return versions


@router.get("/{memory_id}", response_model=MemoryItemResponse)
async def get_memory(
    memory_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    item = await service.get_memory(user_id=current_user.id, memory_id=memory_id)
    return _memory_to_response(item)


@router.delete("/{memory_id}", status_code=204)
async def delete_memory(
    memory_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
):
    _require_memory_enabled()
    service = MemoryService(db)
    await service.forget(
        user_id=current_user.id,
        memory_id=memory_id,
        reason="user_deleted",
        is_admin=current_user.is_admin,
    )
