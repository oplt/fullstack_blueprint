"""Memory request validation at the HTTP boundary."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.memory import router as memory_router
from backend.modules.memory.domain import (
    MemoryLevel,
    MemorySearchStatus,
    MemoryType,
    MemoryWriteResult,
)
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.schemas import MemorySearchRequestBody, MemoryWriteRequest
from backend.tests.unit.memory.test_hybrid_search import item
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient
from pydantic import ValidationError


@pytest.mark.parametrize("level", ["unknown", "", "USER"])
def test_search_rejects_invalid_level(level: str) -> None:
    with pytest.raises(ValidationError):
        MemorySearchRequestBody(query="project", memory_levels=[level])


def test_unsupported_organization_scope_is_rejected_instead_of_downgraded():
    with pytest.raises(ValidationError):
        MemorySearchRequestBody.model_validate({"query": "policy", "organization_id": "other"})


@pytest.mark.parametrize(
    "field,value", [("memory_level", "bogus"), ("memory_type", "bogus"), ("privacy", "bogus")]
)
def test_write_rejects_invalid_enums(field: str, value: str) -> None:
    payload = {"content": "The user prefers FastAPI.", "memory_level": "user", field: value}
    with pytest.raises(ValidationError):
        MemoryWriteRequest.model_validate(payload)


def test_export_contract_declares_the_stream_format():
    app = FastAPI()
    app.include_router(memory_router.router, prefix="/memory")
    content = app.openapi()["paths"]["/memory/export"]["get"]["responses"]["200"]["content"]
    assert set(content) == {"application/x-ndjson"}


def test_search_response_distinguishes_provider_and_final_scores():
    record = item(score=0.3)
    record.channel_ranks = {"semantic": 1, "lexical": 2}
    MemoryRanker().rank([record], query="ID-9472")
    payload = memory_router._memory_to_response(record)
    assert payload.score == 0.3
    assert payload.ranking_score != payload.score
    assert payload.channel_ranks == {"semantic": 1, "lexical": 2}


@pytest.mark.asyncio
async def test_empty_partial_search_keeps_legacy_list_and_status_header(monkeypatch):
    service = SimpleNamespace(
        recall=AsyncMock(return_value=[]), last_search_status=MemorySearchStatus.PARTIAL
    )
    monkeypatch.setattr(memory_router, "MemoryService", lambda _: service)
    monkeypatch.setattr(memory_router, "_require_memory_enabled", lambda: None)
    response = Response()
    result = await memory_router.search_memories(
        MemorySearchRequestBody(query="ID-9472"),
        response,
        db=object(),
        current_user=SimpleNamespace(id="user-1"),
    )
    assert result == []
    assert response.headers["X-Memory-Search-Status"] == "partial"


@pytest.mark.parametrize(
    "payload",
    [
        {"query": "x", "memory_levels": ["session"]},
        {"query": "x", "memory_levels": ["project"]},
        {"query": "x", "memory_levels": ["bogus"]},
    ],
)
def test_invalid_search_scope_is_an_http_422(payload):
    app = FastAPI()
    app.include_router(memory_router.router, prefix="/memory")
    app.dependency_overrides[memory_router.get_db] = lambda: None
    app.dependency_overrides[memory_router.get_current_principal] = lambda: SimpleNamespace(id="u")
    with TestClient(app) as client:
        assert client.post("/memory/search", json=payload).status_code == 422


@pytest.mark.parametrize("header,code", [(None, 428), ("0", 422), ("stale", 422)])
def test_review_requires_a_valid_expected_version(header, code):
    with pytest.raises(HTTPException) as error:
        memory_router._review_version(header)
    assert error.value.status_code == code


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", [False, True])
async def test_export_has_full_records_and_explicit_partial_footer(monkeypatch, interrupt):
    available = item()
    available.id = "registry:available"
    unavailable = item()
    unavailable.id, unavailable.content, unavailable.content_available = (
        "registry:missing",
        "",
        False,
    )

    async def rows(_user_id):
        yield available
        yield unavailable
        if interrupt:
            raise RuntimeError("Private failure details")

    monkeypatch.setattr(memory_router, "_require_memory_enabled", lambda: None)
    monkeypatch.setattr(memory_router, "MemoryService", lambda _: object())
    monkeypatch.setattr(
        memory_router, "MemoryManagement", lambda _: SimpleNamespace(export_rows=rows)
    )
    response = await memory_router.export_memories(
        db=object(), current_user=SimpleNamespace(id="u")
    )
    chunks = [chunk async for chunk in response.body_iterator]
    result = [json.loads(chunk) for chunk in chunks]
    assert response.media_type == "application/x-ndjson"
    assert response.headers["cache-control"] == "no-store"
    assert result[0]["kind"] == "manifest"
    assert result[1]["record"]["content"] == available.content
    assert result[2]["record"]["content_available"] is False
    assert result[-1] == {
        "kind": "summary",
        "status": "partial",
        "record_count": 2,
        "unavailable_count": 1,
        "interrupted": interrupt,
    }
    assert "Private failure details" not in "".join(chunks)


@pytest.mark.asyncio
async def test_export_failure_before_first_record_is_unavailable_not_empty(monkeypatch):
    class FailingRows:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise RuntimeError("Private failure details")

    def rows(_user_id):
        return FailingRows()

    monkeypatch.setattr(memory_router, "_require_memory_enabled", lambda: None)
    monkeypatch.setattr(memory_router, "MemoryService", lambda _: object())
    monkeypatch.setattr(
        memory_router, "MemoryManagement", lambda _: SimpleNamespace(export_rows=rows)
    )
    with pytest.raises(HTTPException) as error:
        await memory_router.export_memories(db=object(), current_user=SimpleNamespace(id="u"))
    assert error.value.status_code == 503
    assert error.value.detail == "Memory export unavailable"


def _write_failure(reason: str) -> MemoryWriteResult:
    return MemoryWriteResult(
        memory_id="",
        memory_level=MemoryLevel.USER,
        memory_type=MemoryType.PREFERENCE,
        accepted=False,
        rejection_reason=reason,
    )


@pytest.mark.parametrize(
    "reason",
    ["embedding_unavailable", "native_write_failed", "remote_write_uncertain", "mem0_unavailable"],
)
def test_transient_write_failures_map_to_503(reason: str) -> None:
    with pytest.raises(HTTPException) as error:
        memory_router._raise_write_failure(_write_failure(reason))
    assert error.value.status_code == 503


def test_version_chain_conflict_maps_to_409() -> None:
    with pytest.raises(HTTPException) as error:
        memory_router._raise_write_failure(_write_failure("version_chain_changed"))
    assert error.value.status_code == 409


def test_policy_rejection_remains_structured_not_success() -> None:
    memory_router._raise_write_failure(_write_failure("confidence_below_threshold"))
