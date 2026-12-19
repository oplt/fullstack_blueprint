"""Current citation source previews allow an omitted revision identifier."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.rag import router
from fastapi import Response


@pytest.mark.asyncio
async def test_current_source_without_revision_id(monkeypatch):
    row = SimpleNamespace(
        id="chunk",
        document_id="doc",
        revision_id="revision",
        chunk_index=0,
        content="Source text",
        metadata_json="{}",
    )
    scoped = AsyncMock(return_value=[row])
    monkeypatch.setattr(router, "_require_rag_enabled", lambda: None)
    monkeypatch.setattr(
        router,
        "RagReadService",
        lambda _db: SimpleNamespace(
            get_chunks_by_ids_for_scope=scoped,
            get_current_pdf_source_key=AsyncMock(return_value=None),
        ),
    )
    response = Response()
    result = await router.get_citation_source(
        "doc", "chunk", response, None, None, SimpleNamespace(id="user")
    )
    assert result.content == "Source text"
    assert result.revision_id == "revision"
    assert response.headers["Cache-Control"] == "private, no-store"
    scoped.assert_awaited_once_with(
        ["chunk"],
        user_id="user",
        project_id=None,
        document_ids=["doc"],
        current_only=True,
    )


@pytest.mark.asyncio
async def test_stale_source_revision_remains_unavailable(monkeypatch):
    row = SimpleNamespace(id="chunk", revision_id="current", chunk_index=0)
    monkeypatch.setattr(router, "_require_rag_enabled", lambda: None)
    monkeypatch.setattr(
        router,
        "RagReadService",
        lambda _db: SimpleNamespace(
            get_chunks_by_ids_for_scope=AsyncMock(return_value=[row]),
        ),
    )
    with pytest.raises(router.HTTPException) as error:
        await router.get_citation_source(
            "doc", "chunk", Response(), "old", None, SimpleNamespace(id="user")
        )
    assert error.value.status_code == 404
