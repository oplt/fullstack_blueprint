"""Webhook operation fencing adds one nullable unique-attempt token."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
async def test_baseline_has_nullable_operation_token(migrated_db):
    config, db = migrated_db
    assert (
        await db.scalar(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name='messaging_installations' "
                "AND column_name='operation_token'"
            )
        )
        == "YES"
    )
    await db.rollback()
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.check, config)
