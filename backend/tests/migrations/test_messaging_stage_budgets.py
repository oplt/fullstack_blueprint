import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.parametrize("migrated_db", ["0038"], indirect=True)
async def test_0039_backfills_split_budgets_and_deadline_conservatively(migrated_db):
    config, db = migrated_db
    await db.execute(
        text(
            "INSERT INTO users "
            "(id,email,password_hash,is_active,is_verified,is_admin,mfa_enabled,created_at) "
            "VALUES ('owner','owner@example.test','x',true,true,false,false,now())"
        )
    )
    await db.execute(
        text(
            "INSERT INTO messaging_links "
            "(id,user_id,provider,address,status,generation,created_at,last_inbound_at,"
            "installation_scope,binding_epoch) "
            "VALUES ('link','owner','telegram','50001','active',0,now(),now(),'legacy',0)"
        )
    )
    await db.execute(
        text(
            "INSERT INTO messaging_jobs "
            "(id,link_id,provider,event_key,direction,text,status,attempt_count,"
            "next_attempt_at,created_at,installation_scope) "
            "VALUES ('job','link','telegram','in:1','inbound','retained','failed',3,"
            "now(),now(),'legacy')"
        )
    )
    await db.commit()

    await asyncio.to_thread(command.upgrade, config, "head")

    row = (
        await db.execute(
            text(
                "SELECT generation_attempt_count, delivery_attempt_count, "
                "admission_deferrals, deadline_at > created_at "
                "FROM messaging_jobs WHERE id='job'"
            )
        )
    ).one()
    assert row == (3, 3, 0, True)
