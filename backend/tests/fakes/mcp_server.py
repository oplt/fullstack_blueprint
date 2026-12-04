"""Small deterministic MCP server description used by integration tests."""

from backend.modules.mcp.registry import Server

SERVER = Server(
    name="test",
    endpoint="https://example.com/mcp",
    read_only_tools={"search"},
)
CATALOG = [
    {
        "name": "search",
        "description": "read",
        "schema": {"type": "object", "properties": {}},
        "output_schema": None,
        "annotations": {},
        "fingerprint_format": 2,
    }
]
