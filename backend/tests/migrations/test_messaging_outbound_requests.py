"""The outbound retry ledger upgrades existing messaging databases in place."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
@pytest.mark.parametrize("migrated_db", ["0036"], indirect=True)
async def test_outbound_request_ledger_upgrade_and_downgrade(migrated_db):
    config, db = migrated_db
    await asyncio.to_thread(command.upgrade, config, "0037")
    assert await db.scalar(text("SELECT to_regclass('messaging_outbound_requests')"))
    await db.rollback()

    await asyncio.to_thread(command.downgrade, config, "0036")
    assert await db.scalar(text("SELECT to_regclass('messaging_outbound_requests')")) is None
