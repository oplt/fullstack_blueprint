"""Fresh messaging schemas include durable binding and lease fencing."""

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]


async def test_baseline_has_job_and_link_fencing(migrated_db):
    _, db = migrated_db
    columns = (
        await db.execute(
            text(
                "SELECT table_name,column_name,column_default,is_nullable "
                "FROM information_schema.columns WHERE table_name IN "
                "('messaging_jobs','messaging_links')"
            )
        )
    ).all()
    by_column = {(r.table_name, r.column_name): r for r in columns}
    for table in ("messaging_jobs", "messaging_links"):
        assert by_column[table, "binding_epoch"].column_default == "0"
        assert by_column[table, "binding_epoch"].is_nullable == "NO"
    assert ("messaging_jobs", "claim_token") in by_column
    assert ("messaging_jobs", "lease_expires_at") in by_column
    assert ("messaging_jobs", "installation_generation") in by_column
