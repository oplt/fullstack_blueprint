from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.api.router import build_api_router
from backend.core.config import Settings, settings
from backend.modules.agents.contracts import ToolExecutionContext, ToolExecutionDenied
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.mcp import registry
from backend.modules.mcp import service as mcp_service
from backend.modules.mcp import tools as mcp_tools
from backend.modules.mcp.client import (
    _list,
    _result_payload,
    check_schema,
    descriptor,
    validate_arguments,
)
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.registry import (
    Server,
    descriptor_hash,
    executable_tool,
    revision_catalog,
    tool_id,
    tool_revision_hash,
)
from backend.modules.mcp.router import router as mcp_router
from backend.modules.mcp.schemas import ToolConsent
from backend.modules.mcp.tools import RemoteArguments, handler
from fastapi import HTTPException
from jsonschema import ValidationError
from pydantic import SecretStr
from pydantic import ValidationError as PydanticValidationError

SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
    "additionalProperties": False,
}
SERVER = Server(
    name="test", endpoint="https://example.com/mcp", read_only_tools={"search", "shell.exec"}
)


def test_public_consent_requires_reviewed_connection_revision():
    with pytest.raises(PydanticValidationError):
        ToolConsent(tool_ids=[])


def test_enabled_mcp_rejects_missing_encryption_key_at_startup(monkeypatch):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "INTEGRATIONS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_CREDENTIAL_KEY", SecretStr(""))
    monkeypatch.setattr(settings, "INTEGRATION_CREDENTIAL_KEY", SecretStr(""))
    monkeypatch.setattr(settings, "AI_MCP_SERVERS_JSON", "[]")
    with pytest.raises(RuntimeError, match="MCP configuration"):
        registry.validate_configuration()


def test_disabled_mcp_does_not_load_optional_sdk_or_validate_credentials(monkeypatch):
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", False)
    monkeypatch.setattr(settings, "AI_MCP_SERVERS_JSON", "not json")
    registry.validate_configuration()


def test_explicit_read_only_allowlist_and_blocklist():
    for name in ("send_email", "shell.exec"):
        assert (
            descriptor(SERVER, SimpleNamespace(name=name, description="", inputSchema=SCHEMA))
            is None
        )
    assert (
        descriptor(SERVER, SimpleNamespace(name="search", description="", inputSchema=SCHEMA))
        is not None
    )


@pytest.mark.asyncio
async def test_personal_connection_rejects_organization_scope_before_database_access():
    execute = handler("owner", "connection", "tool", "revision")
    context = ToolExecutionContext(
        user_id="owner",
        tenant_id="owner",
        organization_id="org",
        run_id="run",
        permissions=frozenset({"ai.tool.read"}),
    )
    with pytest.raises(ToolExecutionDenied):
        await execute(RemoteArguments({}), context)


@pytest.mark.asyncio
async def test_platform_outage_is_a_transient_mcp_error(monkeypatch):
    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(mcp_tools, "SessionLocal", Session)
    monkeypatch.setattr(
        mcp_tools,
        "PlatformConfigService",
        lambda _db: SimpleNamespace(ensure_module_enabled=AsyncMock()),
    )
    monkeypatch.setattr(
        mcp_tools,
        "McpService",
        lambda _db: SimpleNamespace(execute=AsyncMock(side_effect=HTTPException(503))),
    )
    context = ToolExecutionContext(
        user_id="owner",
        tenant_id="owner",
        run_id="run",
        permissions=frozenset({"ai.tool.read"}),
    )
    with pytest.raises(AiProviderError) as error:
        await handler("owner", "connection", "tool", "revision")(RemoteArguments({}), context)
    assert error.value.kind == AiErrorKind.TRANSIENT
    assert error.value.retryable


def test_json_schema_and_argument_validation():
    validate_arguments({"query": "hello"}, SCHEMA)
    with pytest.raises(ValidationError):
        validate_arguments({"query": 123}, SCHEMA)
    with pytest.raises(ValueError):
        check_schema(
            {"type": "object", "properties": {"x": {"$ref": "https://evil.invalid/schema"}}}
        )


def test_local_schema_reference_is_supported_without_remote_resolution():
    schema = {
        "type": "object",
        "$defs": {"query": {"type": "string", "minLength": 1}},
        "properties": {"query": {"$ref": "#/$defs/query"}},
        "required": ["query"],
    }
    validate_arguments({"query": "hello"}, schema)
    with pytest.raises(ValidationError):
        validate_arguments({"query": ""}, schema)


def test_schema_reference_cycles_are_rejected():
    with pytest.raises(ValueError, match="Cyclic"):
        check_schema(
            {
                "type": "object",
                "$defs": {"loop": {"$ref": "#/$defs/loop"}},
                "properties": {"value": {"$ref": "#/$defs/loop"}},
            }
        )


def test_schema_rejects_resource_rebinding_and_non_json_arguments():
    for keyword in ("$id", "$schema", "$anchor", "uniqueItems"):
        with pytest.raises(ValueError):
            check_schema({"type": "object", "properties": {"x": {keyword: True}}})
    with pytest.raises(ValueError):
        validate_arguments({"x": float("nan")}, {"type": "object"})


def test_local_schema_pointer_preserves_empty_property_name():
    schema = {
        "type": "object",
        "$defs": {"": {"type": "string"}},
        "properties": {"value": {"$ref": "#/$defs/"}},
    }
    validate_arguments({"value": "ok"}, schema)
    with pytest.raises(ValidationError):
        validate_arguments({"value": 7}, schema)


def test_local_schema_pointer_decodes_escaped_segments_only():
    schema = {
        "type": "object",
        "$defs": {"a/b": {"type": "string"}},
        "properties": {"value": {"$ref": "#/$defs/a~1b"}},
    }
    validate_arguments({"value": "ok"}, schema)
    with pytest.raises(ValueError):
        check_schema({"type": "object", "properties": {"x": {"$ref": "#/$defs/a~2b"}}})
    with pytest.raises(ValueError):
        check_schema({"type": "object", "properties": {"x": {"$ref": "#/$defs/%2F"}}})


def test_descriptor_revision_tracks_full_metadata_and_removal():
    base = {
        "name": "search",
        "description": "a" * 1000,
        "schema": SCHEMA,
        "output_schema": None,
        "annotations": {},
        "fingerprint_format": 2,
    }
    changed = {**base, "description": base["description"] + "changed"}
    assert descriptor_hash(base) != descriptor_hash(changed)
    assert descriptor_hash(base) != descriptor_hash({**base, "output_schema": {"type": "object"}})
    first = revision_catalog([base], [])
    removed = revision_catalog([], first)
    assert not executable_tool(SERVER, removed[0])
    revived = revision_catalog([base], removed)
    assert tool_revision_hash(revived[0], SERVER.endpoint_hash) != tool_revision_hash(
        first[0], SERVER.endpoint_hash
    )


@pytest.mark.asyncio
async def test_duplicate_remote_name_rejected_even_when_first_descriptor_is_invalid():
    session = SimpleNamespace(
        list_tools=AsyncMock(
            side_effect=[
                SimpleNamespace(
                    tools=[
                        SimpleNamespace(
                            name="search", description="", inputSchema={"type": "array"}
                        )
                    ],
                    nextCursor="next",
                ),
                SimpleNamespace(
                    tools=[SimpleNamespace(name="search", description="", inputSchema=SCHEMA)],
                    nextCursor=None,
                ),
            ]
        )
    )
    with pytest.raises(ValueError, match="Duplicate MCP tool name"):
        await _list(session, SERVER)


def test_identifier_binds_connection_and_name_but_not_descriptor_revision():
    data = {"name": "search", "description": "read", "schema": SCHEMA}
    a = "32a57dbd-4ebf-4f2d-8119-dabfac815e1a"
    b = "42a57dbd-4ebf-4f2d-8119-dabfac815e1a"
    assert tool_id(a, data) != tool_id(b, data)
    assert tool_id(a, data) == tool_id(a, {**data, "description": "changed"})
    assert tool_id(a, data) != tool_id(a, {**data, "name": "other"})
    assert len(tool_id(a, data)) <= 64


def test_legacy_allowlist_is_not_an_approval():
    server = Server(name="old", endpoint="https://example.com/mcp", tool_allowlist={"search"})
    assert (
        descriptor(server, SimpleNamespace(name="search", description="", inputSchema=SCHEMA))
        is None
    )


def test_connection_server_defaults_match_deployed_revision():

    columns = McpConnection.__table__.c
    assert columns.status.server_default is not None
    assert columns.status.server_default.arg == "pending"
    assert columns.generation.server_default is not None
    assert columns.generation.server_default.arg == "0"


def test_schema_work_budget_rejects_large_compositions():
    with pytest.raises(ValueError, match=r"complexity|work|nodes"):
        check_schema({"type": "object", "allOf": [{"type": "object"} for _ in range(2500)]})


def test_result_truncation_uses_bytes_and_reports_incompleteness():
    result = _result_payload(
        SimpleNamespace(
            content=[SimpleNamespace(type="text", text="é" * 20000)], structuredContent=None
        )
    )
    assert len(result["content"].encode("utf-8")) <= 20_000
    assert result["truncated"] is True


def test_configuration_routes_are_registered_under_mcp_router():
    paths = {
        (method, route.path) for route in mcp_router.routes for method in route.methods or set()
    }
    assert ("GET", "/admin/servers") in paths
    assert ("PUT", "/admin/servers/{name}") in paths


def test_configuration_routes_are_registered_only_when_mcp_is_enabled(monkeypatch):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "INTEGRATIONS_ENABLED", True)
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", True)
    enabled_paths = {
        (method, route.path)
        for route in build_api_router().routes
        if hasattr(route, "methods")
        for method in route.methods or set()
    }
    assert ("GET", "/api/v1/mcp/admin/servers") in enabled_paths
    assert ("PUT", "/api/v1/mcp/admin/servers/{name}") in enabled_paths
    monkeypatch.setattr(settings, "AI_MCP_ENABLED", False)
    disabled_paths = {
        route.path for route in build_api_router().routes if route.path.startswith("/api/v1/mcp")
    }
    assert disabled_paths == set()


def test_security_fingerprint_ignores_cosmetic_metadata_but_tracks_authorization():
    base = Server(
        name="test",
        endpoint="https://example.com/mcp",
        enabled=True,
        read_only_tools={"search"},
    )
    cosmetic = base.model_copy(update={"display_name": "Renamed", "description": "Docs"})
    permission = base.model_copy(update={"read_only_tools": {"search", "list"}})
    assert base.endpoint_hash == cosmetic.endpoint_hash
    assert base.endpoint_hash != permission.endpoint_hash


@pytest.mark.usefixtures("enable_mcp")
def test_allowlist_removal_disables_only_affected_environment_server(monkeypatch):
    monkeypatch.setattr(settings, "AI_MCP_ALLOWED_HOSTS", ["keep.example"])
    monkeypatch.setattr(
        settings,
        "AI_MCP_SERVERS_JSON",
        '[{"name":"keep","endpoint":"https://keep.example/mcp","enabled":true},'
        '{"name":"remove","endpoint":"https://remove.example/mcp","enabled":true},'
        '{"name":"disabled","endpoint":"https://keep.example/mcp"}]',
    )
    assert set(registry.servers()) == {"keep"}
    assert set(registry.servers(for_review=True)) == {"keep", "remove", "disabled"}


def test_read_tool_policy_changes_authorization_and_restricts_scopes():
    policy = registry.ReadToolPolicy(required_scopes=("issues:read",), timeout_seconds=2)
    server = SERVER.model_copy(update={"read_tool_policies": {"search": policy}})
    assert server.endpoint_hash != SERVER.endpoint_hash
    assert not registry.tool_scopes_allowed(server, "search", [])
    assert registry.tool_scopes_allowed(server, "search", ["issues:read"])
    assert registry.tool_timeout(server, "search") == 2


def test_mcp_allowed_hosts_accepts_json_and_comma_separated_values(monkeypatch):
    monkeypatch.setenv("AI_MCP_ALLOWED_HOSTS", '["Tools.Example.com", "api.example.com"]')
    settings_from_json = Settings()
    assert settings_from_json.AI_MCP_ALLOWED_HOSTS == [
        "api.example.com",
        "tools.example.com",
    ]
    monkeypatch.setenv("AI_MCP_ALLOWED_HOSTS", "B.example.com, a.example.com")
    settings_from_csv = Settings()
    assert settings_from_csv.AI_MCP_ALLOWED_HOSTS == ["a.example.com", "b.example.com"]


@pytest.mark.asyncio
async def test_service_resolves_the_database_effective_catalog(monkeypatch):
    effective = AsyncMock(return_value={"test": SERVER})
    monkeypatch.setattr(mcp_service, "effective_catalog", effective)
    service = mcp_service.McpService(None)  # type: ignore[arg-type]  # repository is unused here
    row = SimpleNamespace(server_name="test", endpoint_hash=SERVER.endpoint_hash)
    assert await service.catalog() == {"test": SERVER}
    assert await service.server_for(row) == SERVER
    assert effective.await_count == 2
