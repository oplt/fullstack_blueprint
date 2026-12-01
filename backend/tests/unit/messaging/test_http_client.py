from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.messaging import http_client


@pytest.mark.asyncio
async def test_provider_http_client_reuses_safe_client_and_closes_it(monkeypatch):
    created = []

    def factory(**options):
        client = SimpleNamespace(is_closed=False, aclose=AsyncMock())
        created.append((client, options))
        return client

    monkeypatch.setattr(http_client.httpx, "AsyncClient", factory)
    first = http_client.provider_http_client()
    assert http_client.provider_http_client() is first
    assert created[0][1]["trust_env"] is False
    assert created[0][1]["follow_redirects"] is False
    await http_client.close_provider_http_client()
    first.aclose.assert_awaited_once()
