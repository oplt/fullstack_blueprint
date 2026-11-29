from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.ai.repository import AiRepository
from backend.modules.rag.repository import RagRepository


@pytest.mark.asyncio
async def test_ai_summaries_use_three_count_free_queries():
    db = AsyncMock(spec=AsyncSession)
    result = Mock()
    result.scalars.return_value.all.return_value = []
    db.execute.return_value = result
    assert await AiRepository(db).overview_summaries("owner") == ([], [], [])
    assert db.execute.await_count == 3
    for call in db.execute.call_args_list:
        sql = str(call.args[0])
        assert "count(" not in sql and "LIMIT" in sql and "user_id" in sql


@pytest.mark.asyncio
async def test_document_summary_is_count_free_and_excludes_deleted():
    db = AsyncMock(spec=AsyncSession)
    result = Mock()
    result.scalars.return_value.all.return_value = []
    db.execute.return_value = result
    assert await RagRepository(db).list_document_summary("owner") == []
    db.execute.assert_awaited_once()
    sql = str(db.execute.call_args.args[0])
    assert "deleted_at IS NULL" in sql and "LIMIT" in sql and "count(" not in sql
