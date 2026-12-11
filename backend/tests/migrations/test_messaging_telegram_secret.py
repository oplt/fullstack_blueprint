"""Telegram generic webhook secrets are unique while active."""

import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.migration
@pytest.mark.integration
async def test_baseline_has_telegram_secret_unique_index(migrated_db):
    config, db = migrated_db
    definition = await db.scalar(
        text(
            "SELECT indexdef FROM pg_indexes "
            "WHERE indexname='uq_messaging_installation_telegram_secret'"
        )
    )
    assert definition is not None
    assert "UNIQUE" in definition
    assert "webhook_secret_digest" in definition
    await db.rollback()
    await asyncio.to_thread(command.check, config)
