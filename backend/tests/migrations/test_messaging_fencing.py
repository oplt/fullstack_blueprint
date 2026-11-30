import asyncio

import pytest
from backend.modules.identity.models import User
from sqlalchemy import insert, text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.parametrize("migrated_db", ["0019"], indirect=True)
async def test_upgrade_from_0019_preserves_rows_and_matches_models(migrated_db):
    config, db = migrated_db
    await db.execute(
        insert(User), {"id": "owner", "email": "owner@example.test", "password_hash": "x"}
    )
    await db.execute(
        text(
            "INSERT INTO messaging_links "
            "(id,user_id,provider,address,status,generation,created_at,last_inbound_at) "
            "VALUES ('link','owner','telegram','123456','active',0,now(),now())"
        )
    )
    await db.execute(
        text(
            "INSERT INTO messaging_jobs "
            "(id,link_id,provider,event_key,direction,text,status,"
            "attempt_count,next_attempt_at,created_at) "
            "VALUES ('job','link','telegram','in:1','inbound','retained','pending',0,now(),now())"
        )
    )
    await db.commit()
    await asyncio.to_thread(command.upgrade, config, "head")
    assert (
        await db.execute(text("SELECT text,status,error FROM messaging_jobs WHERE id='job'"))
    ).one() == ("retained", "cancelled", "binding_snapshot_missing")
    assert (
        await db.scalar(text("SELECT status FROM messaging_links WHERE id='link'"))
        == "requires_repair"
    )
    await db.rollback()
    await asyncio.to_thread(command.check, config)
