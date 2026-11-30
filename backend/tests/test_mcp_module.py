from types import SimpleNamespace

import pytest
from jsonschema import ValidationError
from pydantic import SecretStr
from pydantic import ValidationError as PydanticValidationError

from backend.core.config import settings
from backend.modules.mcp import registry
from backend.modules.mcp.client import _result_payload, check_schema, descriptor, validate_arguments
from backend.modules.mcp.models import McpConnection
from backend.modules.mcp.registry import Server, tool_id
from backend.modules.mcp.schemas import ToolConsent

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
