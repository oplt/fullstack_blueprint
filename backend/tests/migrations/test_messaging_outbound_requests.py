"""The squashed baseline includes the outbound retry ledger."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
async def test_baseline_has_outbound_request_ledger(migrated_db):
    config, db = migrated_db
    await asyncio.to_thread(command.check, config)
    assert await db.scalar(text("SELECT to_regclass('messaging_outbound_requests')"))
    await db.rollback()
