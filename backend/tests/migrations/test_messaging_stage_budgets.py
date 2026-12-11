"""Fresh messaging jobs have separate bounded processing budgets."""

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]


async def test_baseline_has_split_budgets_and_deadline(migrated_db):
    _, db = migrated_db
    rows = (
        await db.execute(
            text(
                "SELECT column_name,column_default,is_nullable FROM information_schema.columns "
                "WHERE table_name='messaging_jobs'"
            )
        )
    ).all()
    columns = {row.column_name: row for row in rows}
    for name in ("generation_attempt_count", "delivery_attempt_count", "admission_deferrals"):
        assert columns[name].column_default == "0"
        assert columns[name].is_nullable == "NO"
    assert columns["deadline_at"].is_nullable == "NO"
    assert "30 days" in columns["deadline_at"].column_default
