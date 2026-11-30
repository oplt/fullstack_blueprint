"""Bounded SDK client using the existing DNS-pinned HTTPS transport."""

import asyncio
import json
from functools import partial
from typing import Any
from weakref import WeakKeyDictionary

from jsonschema import Draft202012Validator
from referencing import Registry

from backend.core.config import settings
from backend.core.safe_http import secure_http_client_factory
from backend.modules.mcp.metrics import operation
from backend.modules.mcp.registry import Server, descriptor_hash

MAX_PAGES = 8
MAX_SCHEMA_DEPTH = 20
MAX_SCHEMA_REFS = 32
MAX_SCHEMA_NODES = 2048
MAX_SCHEMA_EXPANSIONS = 4096
MAX_VALIDATION_WORK = 100_000
MAX_TOOL_NAME_LENGTH = 160
MAX_TOOLS = 32
BLOCKED = ("admin", "database", "filesystem", "file_system", "shell", "exec", "sudo")


_LIMITS: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


def _concurrency_limit() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    limit = _LIMITS.get(loop)
    if limit is None:
        limit = asyncio.Semaphore(settings.AI_MCP_MAX_CONCURRENT_CALLS)
        _LIMITS[loop] = limit
    return limit


def _resolve_local_ref(root: dict, ref: str) -> object:
    value: object = root
    for raw_part in ref[1:].split("/"):
        if not raw_part:
            continue
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(value, dict) or part not in value:
            raise ValueError("MCP schema reference target is missing")
        value = value[part]
    return value


def _schema_children(item: dict) -> list[object]:
    children: list[object] = []
    for key, value in item.items():
        if key == "$ref":
            continue
        if key in {"properties", "$defs", "definitions", "dependentSchemas"} and isinstance(
            value, dict
        ):
            children.extend(value.values())
        else:
            children.append(value)
    return children


def _check_local_reference_cycles(schema: dict) -> int:
    stack: list[tuple[object, int, frozenset[str]]] = [(schema, 0, frozenset())]
    visited = 0
    while stack:
        visited += 1
        if visited > MAX_SCHEMA_EXPANSIONS:
            raise ValueError("MCP schema reference work limit exceeded")
        item, depth, active_refs = stack.pop()
        if depth > MAX_SCHEMA_DEPTH:
            raise ValueError("Schema reference expansion is too deep")
        if isinstance(item, dict):
            ref = item.get("$ref")
            if ref:
                if ref in active_refs:
                    raise ValueError("Cyclic MCP schema reference")
                stack.append((_resolve_local_ref(schema, ref), depth + 1, active_refs | {ref}))
            stack.extend((child, depth + 1, active_refs) for child in _schema_children(item))
        elif isinstance(item, list):
            stack.extend((value, depth + 1, active_refs) for value in item)

    return visited


def check_schema(schema: dict) -> int:  # noqa: C901 - bounded recursive schema policy
    raw = json.dumps(schema, separators=(",", ":"))
    if len(raw) > settings.AI_MCP_MAX_SCHEMA_BYTES or schema.get("type") != "object":
        raise ValueError("Unsupported or oversized MCP input schema")
    # Local definitions are safe; remote references and regex-bearing keywords are not.
    stack: list[tuple[object, int]] = [(schema, 0)]
    local_refs: list[str] = []
    visited = 0
    while stack:
        visited += 1
        if visited > MAX_SCHEMA_NODES:
            raise ValueError("MCP schema complexity limit exceeded")
        item, depth = stack.pop()
        if depth > MAX_SCHEMA_DEPTH:
            raise ValueError("Schema too deep")
        if isinstance(item, dict):
            if "$ref" in item:
                ref = item["$ref"]
                if not isinstance(ref, str) or not ref.startswith(("#/$defs/", "#/definitions/")):
                    raise ValueError("Remote or unsupported schema reference")
                local_refs.append(ref)
            if set(item) & {"$dynamicRef", "$recursiveRef", "pattern", "patternProperties"}:
                raise ValueError("Unsupported schema keyword")
            stack.extend((child, depth + 1) for child in _schema_children(item))
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    if len(local_refs) > MAX_SCHEMA_REFS:
        raise ValueError("Too many schema references")
    work = _check_local_reference_cycles(schema)
    Draft202012Validator.check_schema(schema)
    return work


def validate_arguments(arguments: dict, schema: dict) -> None:
    if len(json.dumps(arguments)) > settings.AI_MCP_MAX_ARGUMENT_BYTES:
        raise ValueError("MCP arguments too large")
    work = check_schema(schema)
    stack: list[object] = [arguments]
    nodes = 0
    while stack:
        value = stack.pop()
        nodes += 1
        if nodes * work > MAX_VALIDATION_WORK:
            raise ValueError("MCP argument validation work limit exceeded")
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    Draft202012Validator(schema, registry=Registry()).validate(arguments)


def descriptor(server: Server, tool: Any, *, review: bool = False) -> dict | None:
    name = tool.name
    if not review and (
        name not in server.read_only_tools or any(s in name.lower() for s in BLOCKED)
    ):
        return None
    if not name or len(name) > MAX_TOOL_NAME_LENGTH:
        return None
    schema = tool.inputSchema
    try:
        check_schema(schema)
    except Exception:  # Malformed/unsupported remote schema is never exposed.
        return None
    return {"name": name, "description": (tool.description or "")[:1000], "schema": schema}


async def _list(session, server: Server, *, review: bool = False) -> list[dict]:
    found: dict[str, dict] = {}
    cursor = None
    seen_cursors: set[str] = set()
    for _ in range(MAX_PAGES):
        page = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
        for tool in page.tools:
            value = descriptor(server, tool, review=review)
            if value:
                if value["name"] in found:
                    raise ValueError("Duplicate MCP tool name")
                found[value["name"]] = value
                if len(found) > MAX_TOOLS:
                    raise ValueError("MCP catalog exceeded tool limit")
        cursor = page.nextCursor
        if not cursor:
            return list(found.values())
        if cursor in seen_cursors:
            raise ValueError("MCP catalog returned a repeated cursor")
        seen_cursors.add(cursor)
    raise ValueError("MCP catalog exceeded page limit")


async def discover(
    server: Server,
    headers: dict[str, str],
    *,
    timeout_seconds: float | None = None,
    review: bool = False,
) -> list[dict]:
    from mcp import ClientSession  # noqa: PLC0415
    from mcp.client.streamable_http import streamablehttp_client  # noqa: PLC0415

    async with (
        operation(
            "discovery",
            timeout_seconds or settings.AI_MCP_DISCOVERY_TIMEOUT_SECONDS,
            _concurrency_limit(),
        ),
        streamablehttp_client(
            server.endpoint,
            headers=headers,
            httpx_client_factory=partial(
                secure_http_client_factory,
                allowed_origin=server.endpoint,
                max_response_bytes=settings.AI_MCP_MAX_RESPONSE_BYTES,
            ),
        ) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        return await _list(session, server, review=review)


async def invoke(server: Server, headers: dict[str, str], expected: dict, arguments: dict) -> dict:
    from mcp import ClientSession  # noqa: PLC0415
    from mcp.client.streamable_http import streamablehttp_client  # noqa: PLC0415

    validate_arguments(arguments, expected["schema"])
    async with (
        operation("tool_call", settings.AI_MCP_CALL_TIMEOUT_SECONDS, _concurrency_limit()),
        streamablehttp_client(
            server.endpoint,
            headers=headers,
            httpx_client_factory=partial(
                secure_http_client_factory,
                allowed_origin=server.endpoint,
                max_response_bytes=settings.AI_MCP_MAX_RESPONSE_BYTES,
            ),
        ) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        # Verify the approved descriptor against fresh remote metadata in the same session.
        if descriptor_hash(expected) not in {
            descriptor_hash(item) for item in await _list(session, server)
        }:
            raise ValueError("MCP tool changed; rediscover and approve it again")
        result = await session.call_tool(expected["name"], arguments=arguments)
        if result.isError:
            raise ValueError("Remote MCP tool reported failure")
        return _result_payload(result)


def _result_payload(result: Any) -> dict:
    budget = min(20_000, settings.AI_MCP_MAX_RESPONSE_BYTES)
    parts: list[str] = []
    truncated = False
    for item in result.content:
        if item.type != "text":
            truncated = True
            continue
        raw = item.text.encode("utf-8")
        available = max(0, budget - (1 if parts else 0))
        value = raw[:available].decode("utf-8", errors="ignore")
        truncated |= len(raw) > available
        if value:
            budget -= len(value.encode("utf-8")) + (1 if parts else 0)
            parts.append(value)
    structured = getattr(result, "structuredContent", None)
    if not parts and structured is not None:
        raw = json.dumps(structured, ensure_ascii=False).encode("utf-8")
        parts.append(raw[:budget].decode("utf-8", errors="ignore"))
        truncated |= len(raw) > budget
    return {
        "source": "mcp",
        "untrusted": True,
        "content": "\n".join(parts),
        "truncated": truncated,
        "instruction_authority": "data_only",
    }
