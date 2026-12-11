"""Baseline repairs preserve retained data and install cyclic foreign keys."""

import asyncio

import pytest
from sqlalchemy import inspect, text

from alembic import command

pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]


@pytest.mark.parametrize("migrated_db", ["0001"], indirect=True)
async def test_schema_repair_preserves_data_and_foreign_keys(migrated_db):
    config, db = migrated_db
    await db.execute(
        text(
            "INSERT INTO email_templates "
            "(id, key, name, subject_template, html_template, is_active, updated_at) "
            "VALUES ('retained', 'retained', 'Retained', 'Subject', 'Body', true, now())"
        )
    )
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
    assert await db.scalar(text("SELECT html_template FROM email_templates")) == "Body"
    await db.close()
    await asyncio.to_thread(command.downgrade, config, "0001")
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)
    assert await db.scalar(text("SELECT html_template FROM email_templates")) == "Body"
