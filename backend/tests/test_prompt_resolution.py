from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.ai.repository import AiRepository


@pytest.mark.asyncio
async def test_active_version_is_queried_directly_with_template_scope():
    db = AsyncMock(spec=AsyncSession)
    version = SimpleNamespace(id="active")
    db.scalar.return_value = version
    repo = AiRepository(db)
    selected = await repo.select_prompt_version(
        SimpleNamespace(id="template", active_version_id="active")
    )
    assert selected is version
    sql = str(db.scalar.call_args.args[0])
    assert "prompt_template_id" in sql and "ai_prompt_versions.id =" in sql
    db.scalar.assert_awaited_once()


@pytest.mark.asyncio
async def test_missing_active_version_falls_back_to_latest_published_then_latest():
    db = AsyncMock(spec=AsyncSession)
    version = Mock()
    db.scalar.side_effect = [None, None, version]
    selected = await AiRepository(db).select_prompt_version(
        SimpleNamespace(id="template", active_version_id="missing")
    )
    assert selected is version
    queries = [str(call.args[0]) for call in db.scalar.call_args_list]
    assert "is_published" in queries[1]
    assert all("LIMIT" in sql for sql in queries[1:])
    assert all("version_number DESC" in sql for sql in queries[1:])
