"""Receipt uniqueness includes the verified recipient identity."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
@pytest.mark.parametrize("migrated_db", ["0048"], indirect=True)
async def test_0049_scopes_receipt_uniqueness_by_recipient(migrated_db):
    config, db = migrated_db
    await asyncio.to_thread(command.upgrade, config, "0049")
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

    await asyncio.to_thread(command.downgrade, config, "0048")
    definition = await db.scalar(
        text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname='uq_messaging_receipt'"
        )
    )
    assert definition is not None
    assert "recipient_address" not in definition
