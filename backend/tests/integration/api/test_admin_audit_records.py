import httpx
import pytest
from backend.core.audit.repository import AuditRepository
from backend.core.db.dependencies import get_db
from backend.modules.admin.router import router
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.models import User
from fastapi import FastAPI


@pytest.mark.asyncio
async def test_only_admin_reads_committed_audit_records(migrated_db):
    _, db = migrated_db
    repo = AuditRepository(db)
    await repo.log("committed")
    await db.commit()
    await repo.log("rolled_back")
    await db.rollback()
    app = FastAPI()
    app.include_router(router, prefix="/admin")
    user = User(is_admin=False)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_principal] = lambda: user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/admin/audit-logs")).status_code == 403
        user.is_admin = True
        response = await client.get("/admin/audit-logs")
    assert response.status_code == 200
    assert [row["action"] for row in response.json()] == ["committed"]
