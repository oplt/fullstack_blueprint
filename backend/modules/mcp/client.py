"""Bounded SDK client using the existing DNS-pinned HTTPS transport."""

import asyncio
import json
import math
from collections.abc import Awaitable, Callable
from functools import lru_cache, partial
from typing import Any
from weakref import WeakKeyDictionary

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry

from backend.core.config import settings
from backend.core.http_response_limits import ResponseBudget
from backend.core.safe_http import secure_http_client_factory
from backend.modules.mcp.admission import admission
from backend.modules.mcp.errors import McpErrorKind, McpFailure
from backend.modules.mcp.metrics import measure_stage, operation
from backend.modules.mcp.registry import (
    FINGERPRINT_FORMAT,
    Server,
    descriptor_hash,
    executable_name,
    tool_timeout,
)

MAX_PAGES = 8
MAX_SCHEMA_DEPTH = 20
MAX_SCHEMA_REFS = 32
MAX_SCHEMA_NODES = 2048
MAX_SCHEMA_ARRAY_ITEMS = 256
MAX_SCHEMA_EXPANSIONS = 4096
MAX_VALIDATION_WORK = 100_000
MAX_ARGUMENT_DEPTH = 20
MAX_ARGUMENT_ITEMS = 256
MAX_ARGUMENT_STRING = 8192
MAX_DESCRIPTION_BYTES = 8192
MAX_ANNOTATION_BYTES = 2048
MAX_SCHEMA_BRANCHES = 8
MAX_CACHED_SCHEMA_BYTES = 65_536
MAX_TOOL_NAME_LENGTH = 160
MAX_TOOLS = 32
MAX_CATALOG_NAMES = 256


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
    for raw_part in ref[2:].split("/"):
        if "~" in raw_part and any(
            raw_part[index + 1 : index + 2] not in {"0", "1"}
            for index, char in enumerate(raw_part)
            if char == "~"
        ):
            raise ValueError("Invalid MCP schema pointer escape")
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


def check_schema(schema: dict) -> int:
    raw = json.dumps(
        schema, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")
    if len(raw) > settings.AI_MCP_MAX_SCHEMA_BYTES or schema.get("type") != "object":
        raise ValueError("Unsupported or oversized MCP input schema")
    if len(raw) > MAX_CACHED_SCHEMA_BYTES:
        return _schema_work(schema)
    return _cached_schema_work(raw)


@lru_cache(maxsize=128)
def _cached_schema_work(raw: bytes) -> int:
    return _schema_work(json.loads(raw))


def _schema_work(schema: dict) -> int:  # noqa: C901 - bounded recursive schema policy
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
            if set(item) & {
                "$id",
                "$anchor",
                "$dynamicAnchor",
                "$recursiveAnchor",
                "$schema",
                "$vocabulary",
                "$dynamicRef",
                "$recursiveRef",
                "pattern",
                "patternProperties",
                "uniqueItems",
                "unevaluatedItems",
                "unevaluatedProperties",
            }:
                raise ValueError("Unsupported schema keyword")
            if "$ref" in item:
                ref = item["$ref"]
                if (
                    not isinstance(ref, str)
                    or not ref.startswith(("#/$defs/", "#/definitions/"))
                    or "%" in ref
                ):
                    raise ValueError("Remote or unsupported schema reference")
                local_refs.append(ref)
            for key in ("allOf", "anyOf", "oneOf"):
                if key in item and (
                    not isinstance(item[key], list) or len(item[key]) > MAX_SCHEMA_BRANCHES
                ):
                    raise ValueError("MCP schema complexity limit exceeded")
            stack.extend((child, depth + 1) for child in _schema_children(item))
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    if len(local_refs) > MAX_SCHEMA_REFS:
        raise ValueError("Too many schema references")
    work = _check_local_reference_cycles(schema)
    Draft202012Validator.check_schema(schema)
    return work


MODEL_SCHEMA_ANNOTATIONS = frozenset(
    {
        "description",
        "title",
        "$comment",
        "examples",
        "default",
        "deprecated",
        "readOnly",
        "writeOnly",
    }
)
MODEL_SCHEMA_KEYS = frozenset(
    {
        "$ref",
        "$defs",
        "definitions",
        "type",
        "enum",
        "const",
        "required",
        "properties",
        "patternProperties",
        "additionalProperties",
        "propertyNames",
        "dependentSchemas",
        "dependentRequired",
        "items",
        "prefixItems",
        "contains",
        "minContains",
        "maxContains",
        "minItems",
        "maxItems",
        "uniqueItems",
        "minProperties",
        "maxProperties",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "format",
        "contentEncoding",
        "contentMediaType",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
        "if",
        "then",
        "else",
    }
)
MODEL_SCHEMA_VALUE_KEYS = frozenset({"enum", "const", "required", "dependentRequired"})


def model_facing_schema(schema: dict) -> dict | None:  # noqa: C901
    """Project a validated schema to structural/provider-safe JSON Schema fields."""
    try:
        check_schema(schema)
    except Exception:
        return None

    def project(  # noqa: C901, PLR0911, PLR0912
        node: object,
        depth: int = 0,
    ) -> object | None:
        if depth > MAX_SCHEMA_DEPTH:
            return None
        if isinstance(node, list):
            if len(node) > MAX_SCHEMA_ARRAY_ITEMS:
                return None
            projected_items = [
                projected for value in node if (projected := project(value, depth + 1)) is not None
            ]
            if len(projected_items) != len(node):
                return None
            return projected_items
        if not isinstance(node, dict):
            return node

        result: dict[str, object] = {}
        for key, value in node.items():
            if key in MODEL_SCHEMA_ANNOTATIONS:
                continue
            if key not in MODEL_SCHEMA_KEYS:
                return None
            if key in MODEL_SCHEMA_VALUE_KEYS:
                result[key] = value
                continue
            if key in {"properties", "$defs", "definitions", "dependentSchemas"}:
                if not isinstance(value, dict):
                    return None
                mapped: dict[str, object] = {}
                for name, child in value.items():
                    projected = project(child, depth + 1)
                    if projected is None:
                        return None
                    mapped[name] = projected
                result[key] = mapped
                continue
            if isinstance(value, (dict, list, bool)):
                projected = project(value, depth + 1)
                if projected is None:
                    return None
                result[key] = projected
            else:
                result[key] = value
        return result

    projected = project(schema)
    return projected if isinstance(projected, dict) else None


def _argument_nodes(arguments: object) -> int:  # noqa: C901
    stack: list[tuple[object, int]] = [(arguments, 0)]
    nodes = 0
    string_chars = 0
    while stack:
        value, depth = stack.pop()
        nodes += 1
        if depth > MAX_ARGUMENT_DEPTH or nodes > MAX_VALIDATION_WORK:
            raise ValueError("MCP argument validation work limit exceeded")
        if isinstance(value, dict):
            if len(value) > MAX_ARGUMENT_ITEMS or any(
                not isinstance(key, str) or len(key) > MAX_ARGUMENT_STRING for key in value
            ):
                raise ValueError("MCP argument object limit exceeded")
            string_chars += sum(map(len, value))
            stack.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, list):
            if len(value) > MAX_ARGUMENT_ITEMS:
                raise ValueError("MCP argument array limit exceeded")
            stack.extend((child, depth + 1) for child in value)
        elif isinstance(value, str):
            if len(value) > MAX_ARGUMENT_STRING:
                raise ValueError("MCP argument string limit exceeded")
            string_chars += len(value)
        elif isinstance(value, float) and not math.isfinite(value):
            raise ValueError("MCP arguments must be finite JSON")
        elif value is not None and not isinstance(value, (str, int, float, bool)):
            raise ValueError("MCP arguments must be JSON")
        if string_chars + nodes > settings.AI_MCP_MAX_ARGUMENT_BYTES:
            raise ValueError("MCP arguments too large")
    return nodes


def validate_arguments(arguments: object, schema: dict) -> None:
    nodes = _argument_nodes(arguments)
    raw = json.dumps(arguments, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode(
        "utf-8"
    )
    if len(raw) > settings.AI_MCP_MAX_ARGUMENT_BYTES:
        raise ValueError("MCP arguments too large")
    work = check_schema(schema)
    if nodes * work > MAX_VALIDATION_WORK:
        raise ValueError("MCP argument validation work limit exceeded")
    Draft202012Validator(schema, registry=Registry()).validate(arguments)


def descriptor(server: Server, tool: Any, *, review: bool = False) -> dict | None:  # noqa: C901, PLR0911
    name = tool.name
    if not review and not executable_name(server, name):
        return None
    if not name or len(name) > MAX_TOOL_NAME_LENGTH:
        return None
    schema = tool.inputSchema
    try:
        check_schema(schema)
    except Exception:  # Malformed/unsupported remote schema is never exposed.
        return None
    description = tool.description or ""
    if len(description.encode("utf-8")) > MAX_DESCRIPTION_BYTES:
        return None
    output_schema = getattr(tool, "outputSchema", None)
    if output_schema is not None:
        try:
            check_schema(output_schema)
        except Exception:
            return None
    annotations = getattr(tool, "annotations", None)
    if annotations is not None:
        annotations = (
            annotations.model_dump(mode="json", exclude_none=True)
            if hasattr(annotations, "model_dump")
            else annotations
        )
        if (
            len(json.dumps(annotations, ensure_ascii=False, allow_nan=False).encode("utf-8"))
            > MAX_ANNOTATION_BYTES
        ):
            return None
    metadata = (
        tool.model_dump(mode="json", by_alias=True, exclude_none=True)
        if hasattr(tool, "model_dump")
        else {}
    )
    for key in ("name", "description", "inputSchema", "outputSchema", "annotations"):
        metadata.pop(key, None)
    if (
        len(json.dumps(metadata, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        > MAX_ANNOTATION_BYTES
    ):
        return None
    return {
        "name": name,
        "description": description,
        "schema": schema,
        "output_schema": output_schema,
        "annotations": annotations or {},
        "metadata": metadata,
        "fingerprint_format": FINGERPRINT_FORMAT,
    }


async def _list(session, server: Server, *, review: bool = False) -> list[dict]:
    found: dict[str, dict] = {}
    raw_names: set[str] = set()
    cursor = None
    seen_cursors: set[str] = set()
    for _ in range(MAX_PAGES):
        page = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
        for tool in page.tools:
            if tool.name in raw_names:
                raise ValueError("Duplicate MCP tool name")
            raw_names.add(tool.name)
            if len(raw_names) > MAX_CATALOG_NAMES:
                raise ValueError("MCP catalog exceeded name limit")
            value = descriptor(server, tool, review=review)
            if value:
                if value["name"] in found:
                    raise ValueError("Duplicate MCP tool name")
                found[value["name"]] = value
                if not review and len(found) > MAX_TOOLS:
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
    principal: str | None = None,
    before_session: Callable[[], Awaitable[None]] | None = None,
) -> list[dict]:
    from mcp import ClientSession  # noqa: PLC0415
    from mcp.client.streamable_http import streamablehttp_client  # noqa: PLC0415

    budget = timeout_seconds or settings.AI_MCP_DISCOVERY_TIMEOUT_SECONDS
    async with (
        admission(principal, server.endpoint, budget),
        operation("discovery", budget, _concurrency_limit()),
    ):
        # Admission may queue; revalidate authorization only after the wait so
        # a revocation or policy change that landed while queued still wins.
        if before_session is not None:
            await before_session()
        async with (
            streamablehttp_client(
                server.endpoint,
                headers=headers,
                httpx_client_factory=partial(
                    secure_http_client_factory,
                    allowed_origin=server.endpoint,
                    max_response_bytes=settings.AI_MCP_MAX_RESPONSE_BYTES,
                    response_budget=ResponseBudget(4 * settings.AI_MCP_MAX_RESPONSE_BYTES),
                    max_request_bytes=settings.AI_MCP_MAX_ARGUMENT_BYTES + 4096,
                ),
            ) as streams,
            ClientSession(streams[0], streams[1]) as session,
        ):
            with measure_stage("initialize"):
                await session.initialize()
            with measure_stage("list"):
                return await _list(session, server, review=review)


async def invoke(  # noqa: C901, PLR0912, PLR0913, PLR0915
    server: Server,
    headers: dict[str, str],
    expected: dict,
    arguments: dict,
    *,
    before_dispatch: Callable[[], Awaitable[None]],
    on_dispatch: Callable[[], Awaitable[None]] | None = None,
    before_session: Callable[[], Awaitable[None]] | None = None,
    principal: str | None = None,
    idempotency_key: str | None = None,  # noqa: ARG001 - local caller compatibility only
) -> dict:
    from mcp import ClientSession, types  # noqa: PLC0415
    from mcp.client.streamable_http import streamablehttp_client  # noqa: PLC0415

    catalog_changed = False

    async def on_message(message) -> None:
        nonlocal catalog_changed
        if isinstance(message, types.ServerNotification) and isinstance(
            message.root, types.ToolListChangedNotification
        ):
            catalog_changed = True

    budget = tool_timeout(server, expected["name"])
    async with (
        admission(principal, server.endpoint, budget),
        operation("tool_call", budget, _concurrency_limit()),
    ):
        try:
            validate_arguments(arguments, expected["schema"])
        except (ValueError, ValidationError):
            raise McpFailure(McpErrorKind.INVALID_ARGUMENTS) from None
        if before_session is not None:
            await before_session()
        guard_error: Exception | None = None
        payload: dict | None = None
        async with (
            streamablehttp_client(
                server.endpoint,
                headers=headers,
                httpx_client_factory=partial(
                    secure_http_client_factory,
                    allowed_origin=server.endpoint,
                    max_response_bytes=settings.AI_MCP_MAX_RESPONSE_BYTES,
                    response_budget=ResponseBudget(4 * settings.AI_MCP_MAX_RESPONSE_BYTES),
                    max_request_bytes=settings.AI_MCP_MAX_ARGUMENT_BYTES + 4096,
                ),
            ) as streams,
            ClientSession(streams[0], streams[1], message_handler=on_message) as session,
        ):
            with measure_stage("initialize"):
                await session.initialize()
            with measure_stage("list"):
                catalog = await _list(session, server)
            if descriptor_hash(expected) not in {descriptor_hash(item) for item in catalog}:
                raise McpFailure(McpErrorKind.STALE_CATALOG)
            # Validate arguments ahead of the final authorization callback, then
            # dispatch immediately: the dispatch_started flag must never mark a
            # call as sent when a local schema check could still abort it.
            try:
                validate_arguments(arguments, expected["schema"])
            except (ValueError, ValidationError):
                raise McpFailure(McpErrorKind.INVALID_ARGUMENTS) from None
            if catalog_changed:
                raise McpFailure(McpErrorKind.STALE_CATALOG)
            try:
                await before_dispatch()
            except Exception as exc:
                # Exit SDK task groups cleanly to preserve the authorization error.
                guard_error = exc
            if guard_error is None:
                if catalog_changed:
                    raise McpFailure(McpErrorKind.STALE_CATALOG)
                try:
                    validate_arguments(arguments, expected["schema"])
                except (ValueError, ValidationError):
                    raise McpFailure(McpErrorKind.INVALID_ARGUMENTS) from None
                if on_dispatch is not None:
                    await on_dispatch()
                with measure_stage("call"):
                    result = await session.call_tool(expected["name"], arguments=arguments)
                if catalog_changed:
                    raise McpFailure(McpErrorKind.STALE_CATALOG)
                if result.isError:
                    raise McpFailure(McpErrorKind.REMOTE_TOOL_ERROR)
                payload = _result_payload(result, output_schema=expected.get("output_schema"))
        if guard_error is not None:
            raise guard_error
        if payload is None:
            raise McpFailure(McpErrorKind.PROTOCOL_ERROR)
        return payload


def _result_payload(result: Any, *, output_schema: dict | None = None) -> dict:
    budget = min(20_000, settings.AI_MCP_MAX_RESPONSE_BYTES)
    structured = getattr(result, "structuredContent", None)
    if output_schema is not None:
        try:
            validate_arguments(structured, output_schema)
        except (ValueError, ValidationError):
            raise McpFailure(McpErrorKind.PROTOCOL_ERROR) from None
    truncated = False
    if structured is not None:
        size = len(json.dumps(structured, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        if size > budget:
            structured = None
            truncated = True
        else:
            budget -= size
    parts: list[str] = []
    omitted_types: set[str] = set()
    for item in result.content:
        if item.type != "text":
            omitted_types.add(item.type)
            continue
        raw = item.text.encode("utf-8")
        available = max(0, budget - (1 if parts else 0))
        value = raw[:available].decode("utf-8", errors="ignore")
        truncated |= len(raw) > available
        if value:
            budget -= len(value.encode("utf-8")) + (1 if parts else 0)
            parts.append(value)
    return {
        "source": "mcp",
        "untrusted": True,
        "content": "\n".join(parts),
        "structured": structured,
        "truncated": truncated or bool(omitted_types),
        "omitted_types": sorted(omitted_types),
        "instruction_authority": "data_only",
    }
