"""RAG tool output distinguishes no matches from degraded retrieval."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.agents.contracts import ToolExecutionContext, ToolExecutionDenied
from backend.modules.rag import tools as rag_tools


@pytest.fixture(autouse=True)
def _document_scope(monkeypatch):
    monkeypatch.setattr(rag_tools, "_allowed_document_ids", AsyncMock(return_value={"document-1"}))


def context() -> ToolExecutionContext:
    return ToolExecutionContext(user_id="user-1", tenant_id="user-1", run_id="run-1")


def _chunk():
    return SimpleNamespace(
        chunk_id="chunk-1",
        document_id="document-1",
        filename="requirements.pdf",
        content="Authentication uses sessions.",
        score=0.9,
        page_number=2,
        chunk_index=0,
        index_revision_id="revision-1",
    )


@pytest.mark.asyncio
async def test_rag_search_returns_bounded_sources(monkeypatch):
    monkeypatch.setattr(
        rag_tools,
        "RagConfig",
        SimpleNamespace(from_settings=lambda: SimpleNamespace(enabled=True)),
    )
    outcome = SimpleNamespace(
        chunks=[_chunk()],
        degraded=False,
        no_matches=False,
        degradation_reason=None,
    )
    pipeline = SimpleNamespace(retrieval=SimpleNamespace(retrieve=AsyncMock(return_value=outcome)))
    monkeypatch.setattr(
        "backend.modules.rag.service.RagPipelineService",
        lambda _db, _config: pipeline,
    )

    result = await rag_tools.knowledge_search(
        rag_tools.KnowledgeSearchInput(query="authentication"), context()
    )
    assert result.degraded is False
    assert result.no_matches is False
    assert result.chunks[0].chunk_id == "chunk-1"
    assert result.sources == [
        {
            "id": "chunk-1",
            "title": "requirements.pdf",
            "snippet": "Authentication uses sessions.",
            "sourceType": "document",
            "documentId": "document-1",
            "pageNumber": 2,
            "indexRevisionId": "revision-1",
        }
    ]


@pytest.mark.asyncio
async def test_rag_search_discloses_degraded_retrieval(monkeypatch):
    monkeypatch.setattr(
        rag_tools,
        "RagConfig",
        SimpleNamespace(from_settings=lambda: SimpleNamespace(enabled=True)),
    )
    pipeline = SimpleNamespace(
        retrieval=SimpleNamespace(retrieve=AsyncMock(side_effect=RuntimeError("down")))
    )
    monkeypatch.setattr(
        "backend.modules.rag.service.RagPipelineService",
        lambda _db, _config: pipeline,
    )

    result = await rag_tools.knowledge_search(
        rag_tools.KnowledgeSearchInput(query="authentication"), context()
    )
    assert result.degraded is True
    assert result.no_matches is False
    assert result.chunks == []
    assert result.reason == "retrieval_failed"


@pytest.mark.asyncio
async def test_context_documents_constrain_model_selected_search(monkeypatch):
    monkeypatch.setattr(
        rag_tools, "RagConfig", SimpleNamespace(from_settings=lambda: SimpleNamespace(enabled=True))
    )
    retrieve = AsyncMock(
        return_value=SimpleNamespace(
            chunks=[], degraded=False, no_matches=True, degradation_reason=None
        )
    )
    monkeypatch.setattr(
        "backend.modules.rag.service.RagPipelineService",
        lambda *_args: SimpleNamespace(retrieval=SimpleNamespace(retrieve=retrieve)),
    )
    scoped = context().model_copy(update={"document_ids": ("document-1",)})
    await rag_tools.knowledge_search(rag_tools.KnowledgeSearchInput(query="requirements"), scoped)
    assert retrieve.await_args.args[0].filters == {
        "document_ids": ["document-1"],
        "owner_scoped": True,
    }


@pytest.mark.asyncio
async def test_model_cannot_widen_explicit_document_scope(monkeypatch):
    monkeypatch.setattr(
        rag_tools, "RagConfig", SimpleNamespace(from_settings=lambda: SimpleNamespace(enabled=True))
    )
    scoped = context().model_copy(update={"document_ids": ("document-1",)})
    with pytest.raises(ToolExecutionDenied):
        await rag_tools.knowledge_search(
            rag_tools.KnowledgeSearchInput(query="requirements", document_ids=["other-document"]),
            scoped,
        )


@pytest.mark.asyncio
async def test_degraded_empty_outcome_is_not_a_successful_no_match(monkeypatch):
    monkeypatch.setattr(
        rag_tools, "RagConfig", SimpleNamespace(from_settings=lambda: SimpleNamespace(enabled=True))
    )
    outcome = SimpleNamespace(
        chunks=[], degraded=True, no_matches=False, degradation_reason="backend_unavailable"
    )
    monkeypatch.setattr(
        "backend.modules.rag.service.RagPipelineService",
        lambda *_args: SimpleNamespace(
            retrieval=SimpleNamespace(retrieve=AsyncMock(return_value=outcome))
        ),
    )
    output = await rag_tools.knowledge_search(
        rag_tools.KnowledgeSearchInput(query="requirements"), context()
    )
    assert output.degraded is True
    assert output.no_matches is False


@pytest.mark.asyncio
async def test_empty_authoritative_allow_list_never_queries_retrieval(monkeypatch):
    monkeypatch.setattr(
        rag_tools, "RagConfig", SimpleNamespace(from_settings=lambda: SimpleNamespace(enabled=True))
    )
    pipeline = AsyncMock(side_effect=AssertionError("Must not retrieve outside empty scope"))
    monkeypatch.setattr("backend.modules.rag.service.RagPipelineService", pipeline)
    output = await rag_tools.knowledge_search(
        rag_tools.KnowledgeSearchInput(query="requirements"),
        context().model_copy(update={"document_ids": ()}),
    )
    assert output.no_matches is True
    pipeline.assert_not_called()


@pytest.mark.asyncio
async def test_model_cannot_switch_selected_project(monkeypatch):
    monkeypatch.setattr(
        rag_tools, "RagConfig", SimpleNamespace(from_settings=lambda: SimpleNamespace(enabled=True))
    )
    with pytest.raises(ToolExecutionDenied, match="project"):
        await rag_tools.knowledge_search(
            rag_tools.KnowledgeSearchInput(query="requirements", project_id="other-project"),
            context().model_copy(update={"project_id": "selected-project"}),
        )
