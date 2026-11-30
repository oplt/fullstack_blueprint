"""Bounded SDK client using the existing DNS-pinned HTTPS transport."""
import asyncio
import json
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry

from backend.modules.mcp.legacy import secure_http_client_factory
from backend.modules.mcp.registry import Server

MAX_SCHEMA = 16000
MAX_RESULT = 20000
MAX_PAGES = 8
BLOCKED = ("admin", "database", "filesystem", "file_system", "shell", "exec", "sudo")


def check_schema(schema: dict) -> None:
    raw = json.dumps(schema)
    if len(raw) > MAX_SCHEMA or schema.get("type") != "object":
        raise ValueError("Unsupported or oversized MCP input schema")
    # Do not resolve remote or recursive references or evaluate untrusted regexes.
    stack = [(schema, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > 20:
            raise ValueError("Schema too deep")
        if isinstance(item, dict):
            if set(item) & {"$ref", "$dynamicRef", "$recursiveRef", "pattern", "patternProperties"}:
                raise ValueError("Unsupported schema keyword")
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    Draft202012Validator.check_schema(schema)


def validate_arguments(arguments: dict, schema: dict) -> None:
    if len(json.dumps(arguments)) > 16000:
        raise ValueError("MCP arguments too large")
    check_schema(schema)
    Draft202012Validator(schema, registry=Registry()).validate(arguments)


def descriptor(server: Server, tool: Any) -> dict | None:
    name = tool.name
    if name not in server.read_only_tools or any(s in name.lower() for s in BLOCKED):
        return None
    if not name or len(name) > 160:
        return None
    schema = tool.inputSchema
    try:
        check_schema(schema)
    except Exception:  # Malformed/unsupported remote schema is never exposed.
        return None
    return {"name": name, "description": (tool.description or "")[:1000], "schema": schema}


async def _list(session, server: Server) -> list[dict]:
    found: dict[str, dict] = {}
    cursor = None
    for _ in range(MAX_PAGES):
        page = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
        for tool in page.tools:
            value = descriptor(server, tool)
            if value:
                if value["name"] in found:
                    raise ValueError("Duplicate MCP tool name")
                found[value["name"]] = value
        cursor = page.nextCursor
        if not cursor:
            return list(found.values())
    raise ValueError("MCP catalog exceeded page limit")


async def discover(server: Server, headers: dict[str, str]) -> list[dict]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with asyncio.timeout(15):
        async with streamablehttp_client(server.endpoint, headers=headers, httpx_client_factory=secure_http_client_factory) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                return await _list(session, server)


async def invoke(server: Server, headers: dict[str, str], expected: dict, arguments: dict) -> dict:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    validate_arguments(arguments, expected["schema"])
    async with asyncio.timeout(15):
        async with streamablehttp_client(server.endpoint, headers=headers, httpx_client_factory=secure_http_client_factory) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                # Verify the approved descriptor against fresh remote metadata in the same session.
                if expected not in await _list(session, server):
                    raise ValueError("MCP tool changed; rediscover and approve it again")
                result = await session.call_tool(expected["name"], arguments=arguments)
                if result.isError:
                    raise ValueError("Remote MCP tool reported failure")
                # Text only in the first release. No remote HTML, binary data or links are executed.
                parts = []
                remaining = MAX_RESULT
                for item in result.content:
                    if getattr(item, "type", None) == "text" and remaining > 0:
                        value = item.text[:remaining]
                        parts.append(value)
                        remaining -= len(value)
                if not parts and getattr(result, "structuredContent", None) is not None:
                    parts.append(json.dumps(result.structuredContent, ensure_ascii=True)[:MAX_RESULT])
                return {"source": "mcp", "untrusted": True, "content": "\n".join(parts)[:MAX_RESULT], "instruction_authority": "data_only"}
