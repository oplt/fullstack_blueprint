import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import insert

from backend.core.db.dependencies import get_db
from backend.modules.identity.dependencies import get_current_user
from backend.modules.identity.models import User
from backend.modules.messaging.models import MessagingJob, MessagingLink, now
from backend.modules.messaging.router import router
from backend.tests.test_evaluation_run_item_migration import migrated_db

__all__ = ["migrated_db"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_diagnostics_exclude_message_content_and_unknown_error_text(migrated_db):
    _, db = migrated_db
    await db.execute(
        insert(User), {"id": "diag-owner", "email": "diag@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(MessagingLink),
        dict(
            id="diag-link",
            user_id="diag-owner",
            provider="telegram",
            address="123456",
            last_inbound_at=now(),
        ),
    )
    await db.execute(
        insert(MessagingJob),
        dict(
            link_id="diag-link",
            provider="telegram",
            event_key="private-event",
            direction="outbound",
            status="failed",
            text="private-message-sentinel",
            error="unsafe-error-sentinel",
        ),
    )
    await db.commit()
    app = FastAPI()
    app.include_router(router)

    async def database():
        yield db

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(is_admin=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.get("/diagnostics")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    payload = response.text
    assert "sentinel" not in payload
    assert "diag-owner" not in payload
    assert "123456" not in payload
    assert json.loads(payload)["failures_last_24_hours"] == [{"code": "other", "count": 1}]


@pytest.mark.asyncio
async def test_diagnostics_requires_administrator():
    app = FastAPI()
    app.include_router(router)

    async def database():
        yield None

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(is_admin=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.get("/diagnostics")
    assert response.status_code == 403
