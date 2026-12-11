"""Receipt uniqueness includes the verified recipient identity."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
async def test_baseline_scopes_receipt_uniqueness_by_recipient(migrated_db):
    config, db = migrated_db
    definition = await db.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname='uq_messaging_receipt'"
        )
    )
    assert definition is not None
    assert "recipient_address" in definition
    await db.rollback()
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)
