"""The messaging baseline retains tenant and authorization snapshots."""

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.asyncio, pytest.mark.migration, pytest.mark.integration]


async def test_baseline_has_deployment_scope_and_job_snapshot(migrated_db):
    _, db = migrated_db
    rows = (
        await db.execute(
            text(
                "SELECT table_name,column_name,column_default,is_nullable "
                "FROM information_schema.columns WHERE table_name IN "
                "('messaging_installations','messaging_jobs')"
            )
        )
    ).all()
    columns = {(r.table_name, r.column_name): r for r in rows}
    assert "deployment" in columns["messaging_installations", "scope"].column_default
    assert columns["messaging_installations", "allow_text"].column_default == "true"
    for name in (
        "owner_user_id",
        "tenant_id",
        "organization_id",
        "project_id",
        "processing_policy",
    ):
        assert ("messaging_jobs", name) in columns
    assert "deployment" in columns["messaging_jobs", "authorization_scope"].column_default
    assert columns["messaging_jobs", "scope_version"].column_default == "0"
