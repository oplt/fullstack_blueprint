from types import SimpleNamespace

import httpx
import pytest
from backend.core.db.dependencies import get_db
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.mcp.configuration_routes import router
from fastapi import FastAPI


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,path,payload",
    [
        ("GET", "", None),
        ("GET", "/test", None),
        ("POST", "/discover", {"endpoint": "https://tools.example.com/mcp", "auth": "none"}),
        ("POST", "/test/disable", {"expected_revision": "revision"}),
        ("DELETE", "/test", {"expected_revision": "revision"}),
        ("POST", "/test/reset", {"expected_revision": "revision"}),
        ("PUT", "/test", {"endpoint": "https://tools.example.com/mcp"}),
    ],
)
async def test_regular_users_cannot_manage_mcp_servers(method, path, payload):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(
        id="user", is_admin=False
    )

    async def database():
        yield None

    app.dependency_overrides[get_db] = database
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="https://test"
    ) as client:
        response = await client.request(method, "/admin/servers" + path, json=payload)
    assert response.status_code == 403
