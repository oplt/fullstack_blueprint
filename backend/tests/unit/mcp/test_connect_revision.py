from unittest.mock import AsyncMock

import pytest
from backend.modules.mcp import service
from backend.modules.mcp.registry import Server
from backend.modules.mcp.schemas import ConnectRequest
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_connect_rejects_configuration_changed_during_remote_verification(monkeypatch):
    monkeypatch.setattr(service, "require_remote", lambda: None)
    monkeypatch.setattr(service.client, "discover", AsyncMock(return_value=[]))
    server = Server(
        name="test", endpoint="https://tools.example.com/mcp", enabled=True, auth="none"
    )
    database = AsyncMock()
    svc = service.McpService(database)
    monkeypatch.setattr(svc, "integrations", object)
    monkeypatch.setattr(svc, "catalog", AsyncMock(side_effect=[{"test": server}, {}]))
    with pytest.raises(HTTPException) as error:
        await svc.connect("owner", ConnectRequest(server_name="test"))
    assert error.value.status_code == 409
    database.commit.assert_not_awaited()
    assert database.execute.await_count == 2  # catalog and owner reservation only
