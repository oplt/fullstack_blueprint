"""Job reads obey the current document access boundary."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.rag import router
from backend.modules.rag.repository import RagRepository
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql


@pytest.mark.asyncio
async def test_job_lookup_requires_current_document_access():
    db = SimpleNamespace(execute=AsyncMock())
    db.execute.return_value = SimpleNamespace(scalar_one_or_none=lambda: None)
    await RagRepository(db).get_ingestion_job_for_user("job", "user")
    query = db.execute.await_args.args[0]
    sql = str(query.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "rag_ingestion_jobs.user_id = 'user'" in sql
    assert "rag_documents.user_id = 'user'" in sql
    assert "project_members.user_id = 'user'" in sql
    assert "rag_documents.deleted_at IS NULL" in sql


@pytest.mark.asyncio
async def test_job_route_denies_inaccessible_job(monkeypatch):
    scoped = AsyncMock(return_value=None)
    monkeypatch.setattr(router, "_require_rag_enabled", lambda: None)
    monkeypatch.setattr(
        router,
        "RagReadService",
        lambda _db: SimpleNamespace(
            get_ingestion_job_for_user=scoped,
        ),
    )
    with pytest.raises(HTTPException) as error:
        await router.get_job("job", None, SimpleNamespace(id="user"))
    assert error.value.status_code == 404
    scoped.assert_awaited_once_with("job", "user")
