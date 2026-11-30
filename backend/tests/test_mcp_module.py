from types import SimpleNamespace

import pytest
from jsonschema import ValidationError

from backend.modules.mcp.client import check_schema, descriptor, validate_arguments
from backend.modules.mcp.registry import Server, tool_id


SCHEMA = {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"], "additionalProperties": False}
SERVER = Server(name="test", endpoint="https://example.com/mcp", read_only_tools={"search", "shell.exec"})


def test_explicit_read_only_allowlist_and_blocklist():
    for name in ("send_email", "shell.exec"):
        assert descriptor(SERVER, SimpleNamespace(name=name, description="", inputSchema=SCHEMA)) is None
    assert descriptor(SERVER, SimpleNamespace(name="search", description="", inputSchema=SCHEMA)) is not None


def test_json_schema_and_argument_validation():
    validate_arguments({"query": "hello"}, SCHEMA)
    with pytest.raises(ValidationError):
        validate_arguments({"query": 123}, SCHEMA)
    with pytest.raises(ValueError):
        check_schema({"type": "object", "properties": {"x": {"$ref": "https://evil.invalid/schema"}}})


def test_identifier_binds_connection_and_metadata():
    data = {"name": "search", "description": "read", "schema": SCHEMA}
    a = "32a57dbd-4ebf-4f2d-8119-dabfac815e1a"
    b = "42a57dbd-4ebf-4f2d-8119-dabfac815e1a"
    assert tool_id(a, data) != tool_id(b, data)
    assert tool_id(a, data) != tool_id(a, {**data, "description": "changed"})
    assert len(tool_id(a, data)) <= 64


def test_legacy_allowlist_is_not_an_approval():
    server = Server(name="old", endpoint="https://example.com/mcp", tool_allowlist={"search"})
    assert descriptor(server, SimpleNamespace(name="search", description="", inputSchema=SCHEMA)) is None
