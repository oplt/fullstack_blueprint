import asyncio

import pytest
from sqlalchemy import text

from alembic import command


@pytest.mark.asyncio
@pytest.mark.parametrize("migrated_db", ["0037"], indirect=True)
async def test_0038_backfills_deployment_scope_and_job_snapshot(migrated_db):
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
            "INSERT INTO organizations (id,owner_id,name,slug,processing_policy,created_at) "
            "VALUES ('org','owner','Org','org','cloud_allowed',now())"
        )
    )
    await db.execute(
        text(
            "INSERT INTO messaging_installations "
            "(id,provider,owner_user_id,tenant_id,label,status,health_status,generation,"
            "account_scope,created_at,updated_at) "
            "VALUES ('install','telegram','owner','org','label','active','healthy',1,"
            "'50001',now(),now())"
        )
    )
    await db.execute(
        text(
            "INSERT INTO messaging_links "
            "(id,user_id,provider,address,status,generation,created_at,last_inbound_at,"
            "installation_id,installation_scope,binding_epoch) "
            "VALUES ('link','owner','telegram','50001','active',1,now(),now(),"
            "'install','50001',0)"
        )
    )
    await db.execute(
        text(
            "INSERT INTO messaging_jobs "
            "(id,link_id,installation_id,installation_scope,installation_generation,provider,"
            "event_key,direction,text,status,attempt_count,next_attempt_at,created_at) "
            "VALUES ('job','link','install','50001',1,'telegram','in:1','inbound','retained',"
            "'pending',0,now(),now())"
        )
    )
    await db.commit()

    await asyncio.to_thread(command.upgrade, config, "head")

    installation = (
        await db.execute(
            text(
                "SELECT scope, organization_id, project_id, allow_text "
                "FROM messaging_installations WHERE id='install'"
            )
        )
    ).one()
    assert installation == ("deployment", None, None, True)
    job = (
        await db.execute(
            text(
                "SELECT owner_user_id, tenant_id, organization_id, project_id, "
                "processing_policy, authorization_scope, scope_version "
                "FROM messaging_jobs WHERE id='job'"
            )
        )
    ).one()
    assert job == ("owner", "org", None, None, None, "deployment", 1)
