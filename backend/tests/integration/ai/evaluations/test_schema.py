from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import text


def _alembic_head() -> str:
    backend_root = next(
        parent for parent in Path(__file__).resolve().parents if parent.name == "backend"
    )
    config = AlembicConfig(str(backend_root / "alembic.ini"))
    return ScriptDirectory.from_config(config).get_current_head()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_database_schema_matches_alembic_head(evaluation_db):
    """The live schema must be at the repository head with eval constraints."""
    _, db, *_ = evaluation_db
    head = _alembic_head()
    current = await db.scalar(text("SELECT version_num FROM alembic_version"))
    assert current == head

    constraints = set(
        await db.scalars(
            text(
                "SELECT conname FROM pg_constraint WHERE conname IN "
                "('uq_ai_evaluation_run_item_case', 'ck_ai_evaluation_item_issue')"
            )
        )
    )
    assert constraints == {
        "uq_ai_evaluation_run_item_case",
        "ck_ai_evaluation_item_issue",
    }
    columns = set(
        await db.scalars(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'ai_evaluation_runs'"
            )
        )
    )
    assert {"lease_expires_at", "execution_owner", "execution_attempts"} <= columns
