"""Exercise the locked hosted SDK at its HTTP boundary, without live traffic."""

import json
from dataclasses import replace

import httpx
import pytest
import pytest_asyncio
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemoryLevel
from backend.modules.memory.provider import (
    Mem0Client,
    MemoryProviderUnavailableError,
    close_memory_providers,
)


@pytest_asyncio.fixture
async def hosted(monkeypatch):
    sdk = pytest.importorskip("mem0.client.main")
    monkeypatch.setattr(sdk, "capture_client_event", lambda *_a, **_k: None)
    monkeypatch.setattr(sdk, "_maybe_alias_anon_to_email", lambda *_a: None)
    monkeypatch.setattr(sdk.requests, "get", lambda *_a, **_k: pytest.fail("sync ping"))
    requests, responses = [], {}

    def handle(request):
        requests.append(request)
        value = responses.get(request.url.path, {"results": []})
        if request.url.path == "/v1/ping/":
            value = {"org_id": "org", "project_id": "project"}
        if callable(value):
            value = value(request)
        return value if isinstance(value, httpx.Response) else httpx.Response(200, json=value)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(handle), **kw)
    )
    config = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        mem0_mode="hosted",
        mem0_api_key="test-key",
        mem0_base_url="",
        mem0_org_id="org",
        mem0_project_id="project",
    )
    try:
        yield Mem0Client(config), requests, responses
    finally:
        await close_memory_providers()


SCOPE = dict(
    memory_level=MemoryLevel.AGENT, user_id="u", agent_id="a", run_id=None, project_id=None
)


@pytest.mark.asyncio
async def test_real_sdk_add_search_and_shared_initialization(hosted):
    client, requests, responses = hosted
    responses["/v3/memories/add/"] = {"results": [{"id": "m", "event": "ADD"}]}
    result = await client.add(content="A fact", metadata={}, **SCOPE)
    assert result == {"id": "m"}
    payload = json.loads(requests[-1].content)
    assert payload["infer"] is False and payload["user_id"] == "u" and payload["agent_id"] == "a"
    assert payload["metadata"]["app_id"] == client.config.app_id
    assert "filters" not in payload
    other = Mem0Client(client.config)
    assert other.instance_id == client.instance_id
    assert await other.search(query="A fact", top_k=5, **SCOPE) == []
    payload = json.loads(requests[-1].content)
    assert payload["filters"]["user_id"] == "u"
    assert payload["filters"]["agent_id"] == "a"
    assert payload["filters"]["app_id"] == client.config.app_id
    assert sum(request.url.path == "/v1/ping/" for request in requests) == 1


@pytest.mark.asyncio
async def test_hosted_listing_uses_page_size_and_does_not_follow_next_url(hosted):
    client, requests, responses = hosted

    def page(request):
        page = int(request.url.params["page"])
        return {
            "results": [{"id": f"m-{page}", "memory": "same content"}],
            "next": "https://untrusted.invalid/next" if page == 1 else None,
        }

    responses["/v3/memories/"] = page
    records = await client.get_all(top_k=2, **SCOPE)
    assert [row.id for row in records] == ["m-1", "m-2"]
    assert all(request.url.host == "api.mem0.ai" for request in requests)
    assert requests[-1].url.params["page_size"] == "1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,kind,retryable",
    [(401, "authentication", False), (429, "rate_limit", True), (503, "unavailable", True)],
)
async def test_sdk_errors_are_classified_without_private_details(hosted, status, kind, retryable):
    client, _, responses = hosted
    responses["/v3/memories/search/"] = httpx.Response(status, json={"detail": "PRIVATE-RESPONSE"})
    with pytest.raises(MemoryProviderUnavailableError) as error:
        await client.search(query="PRIVATE-QUERY", top_k=5, **SCOPE)
    assert error.value.kind == kind and error.value.retryable == retryable
    assert "PRIVATE" not in str(error.value)


@pytest.mark.asyncio
async def test_missing_get_and_delete_are_distinct_from_malformed_response(hosted):
    client, _, responses = hosted
    responses["/v1/memories/m/"] = httpx.Response(404)
    assert await client.get("m") is None
    await client.delete("m")
    responses["/v1/memories/m/"] = {"unexpected": []}
    with pytest.raises(MemoryProviderUnavailableError, match="invalid_response"):
        await client.get("m")
    responses["/v3/memories/search/"] = {"unexpected": []}
    with pytest.raises(MemoryProviderUnavailableError, match="invalid_response"):
        await client.search(query="fact", top_k=5, **SCOPE)


@pytest.mark.asyncio
async def test_tenant_mismatch_fails_before_any_memory_request(hosted):
    client, requests, _ = hosted
    client = Mem0Client(replace(client.config, mem0_project_id="other"))
    with pytest.raises(MemoryProviderUnavailableError, match="configuration"):
        await client.search(query="fact", top_k=5, **SCOPE)
    assert [request.url.path for request in requests] == ["/v1/ping/"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["malformed", "timeout"])
async def test_unknown_write_outcome_is_never_replayed(hosted, failure):
    client, requests, responses = hosted

    def fail(_request):
        if failure == "timeout":
            raise httpx.ReadTimeout("PRIVATE-RESPONSE")
        return {"unexpected": "PRIVATE-RESPONSE"}

    responses["/v3/memories/add/"] = fail
    with pytest.raises(MemoryProviderUnavailableError) as error:
        await client.add(content="PRIVATE-CONTENT", metadata={}, **SCOPE)
    assert error.value.kind == "outcome_unknown" and not error.value.retryable
    assert "PRIVATE" not in str(error.value)
    assert sum(request.url.path == "/v3/memories/add/" for request in requests) == 1
