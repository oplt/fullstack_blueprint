from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from backend.modules.ai.repository import AiRepository


def _repo(db) -> AiRepository:
    return AiRepository(db)


@pytest.mark.asyncio
async def test_list_dataset_cases_keyset_orders_by_created_at_and_id() -> None:
    """PERF-03: keyset pagination is deterministic on (created_at, id)."""
    repo = _repo(AsyncMock())
    case = SimpleNamespace(created_at=datetime(2026, 1, 1, tzinfo=UTC), id="c-1")
    result = MagicMock()
    result.scalars.return_value.all.return_value = [case]
    repo.db.execute.return_value = result

    cases = await repo.list_dataset_cases_keyset("dataset-1", limit=200, after=None)
    assert cases == [case]

    stmt = repo.db.execute.call_args.args[0]
    compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "ai_evaluation_cases" in compiled
    # First (leftmost) ordering column must be created_at.
    order_by = compiled.split("ORDER BY", 1)[1]
    assert "created_at" in order_by
    assert "id" in order_by


@pytest.mark.asyncio
async def test_dataset_pagination_has_a_unique_ordering_tiebreaker():
    repo = _repo(AsyncMock())
    with patch(
        "backend.modules.ai.repository.paginate_scalars", new_callable=AsyncMock
    ) as paginate:
        await repo.list_datasets_for_user("user")
    statement = paginate.await_args.args[1]
    sql = str(statement).split("ORDER BY", 1)[1].strip()
    assert sql == "ai_evaluation_datasets.updated_at DESC, ai_evaluation_datasets.id DESC"
