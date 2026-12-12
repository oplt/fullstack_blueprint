"""The regenerated baseline matches models and supports safe retry and rollback."""

import asyncio
from io import StringIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from backend.modules.identity.models import User
from sqlalchemy import inspect, text

from alembic import command

pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]
ALEMBIC_SCRIPT_LOCATION = str(Path(__file__).resolve().parents[2] / "alembic")


async def test_baseline_preserves_data_and_foreign_keys_on_repeated_upgrade(migrated_db):
    config, db = migrated_db
    db.add(User(id="retained", email="retained@example.test", password_hash=uuid4().hex))
    await db.commit()
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)
    connection = await db.connection()
    for table, constraint in (
        ("ai_prompt_templates", "fk_template_active_version"),
        ("rag_documents", "fk_rag_documents_current_revision"),
    ):
        keys = await connection.run_sync(
            lambda conn, table=table: inspect(conn).get_foreign_keys(table)
        )
        key = next(key for key in keys if key["name"] == constraint)
        assert key["options"]["ondelete"] == "SET NULL"
    assert (
        await db.scalar(text("SELECT email FROM users WHERE id = 'retained'"))
        == "retained@example.test"
    )


async def test_empty_baseline_can_downgrade_and_upgrade(migrated_db):
    config, db = migrated_db
    await db.close()
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)


async def test_offline_sql_preserves_extension_and_downgrade_safety():
    output = StringIO()
    config = Config(output_buffer=output)
    config.set_main_option("script_location", ALEMBIC_SCRIPT_LOCATION)
    await asyncio.to_thread(command.upgrade, config, "head", sql=True)
    assert "CREATE EXTENSION IF NOT EXISTS vector" in output.getvalue()
    assert "ADD CONSTRAINT fk_template_active_version" in output.getvalue()
    output.seek(0)
    output.truncate()
    await asyncio.to_thread(command.downgrade, config, "0001:base", sql=True)
    statements = output.getvalue()
    assert "RAISE EXCEPTION 'Resolve remote memory purges" in statements
    assert "RAISE EXCEPTION 'Export provider identities" in statements
    assert statements.index("Resolve remote memory purges") < statements.index("DROP TABLE")
