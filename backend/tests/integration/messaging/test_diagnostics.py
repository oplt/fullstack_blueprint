import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from backend.core.db.dependencies import get_db
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.models import User
from backend.modules.messaging import router as messaging_router
from backend.modules.messaging.models import MessagingJob, MessagingLink, now
from backend.modules.messaging.router import router
from fastapi import FastAPI
from sqlalchemy import insert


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
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(is_admin=True)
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
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(is_admin=False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.get("/diagnostics")
    assert response.status_code == 403


@pytest.mark.asyncio
@pytest.mark.integration
async def test_health_separates_worker_provider_and_link_state(migrated_db, monkeypatch):
    _, db = migrated_db
    await db.execute(
        insert(User), {"id": "health-owner", "email": "health@example.test", "password_hash": "x"}
    )
    await db.execute(
        insert(MessagingLink),
        dict(
            id="health-link",
            user_id="health-owner",
            provider="telegram",
            address="123456",
            last_inbound_at=now(),
        ),
    )
    await db.commit()
    monkeypatch.setattr(messaging_router, "_worker_healthy", AsyncMock(return_value=True))
    app = FastAPI()
    app.include_router(router)

    async def database():
        yield db

    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(
        id="health-owner", is_admin=False
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["worker_healthy"] is True
    assert payload["oldest_queue_seconds"] == 0
    telegram = next(item for item in payload["providers"] if item["provider"] == "telegram")
    assert telegram["linked"] is True
    assert telegram["window_open"] is True
    assert telegram["webhook_status"] == "unknown"
    assert "123456" not in response.text
