"""Webhook operation fencing adds one nullable unique-attempt token."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
@pytest.mark.parametrize("migrated_db", ["0047"], indirect=True)
async def test_0048_adds_nullable_operation_token(migrated_db):
    config, db = migrated_db
    await asyncio.to_thread(command.upgrade, config, "0048")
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

    await asyncio.to_thread(command.downgrade, config, "0047")
    assert (
        await db.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name='messaging_installations' "
                "AND column_name='operation_token'"
            )
        )
        == 0
    )
