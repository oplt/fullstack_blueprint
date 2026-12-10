"""Adapt approved remote JSON schemas to the existing typed tool registry."""

import json
import re
import unicodedata
from collections import Counter
from typing import Any

from fastapi import HTTPException
from jsonschema.exceptions import SchemaError
from pydantic import RootModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.session import SessionLocal
from backend.core.processing_policy import allows_external_tools, current_policy
from backend.modules.agents.contracts import (
    ToolDefinition,
    ToolExecutionContext,
    ToolExecutionDenied,
    ToolOrigin,
    ToolSideEffect,
    TypedToolRegistry,
)
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.mcp.client import check_schema, model_facing_schema
from backend.modules.mcp.errors import McpErrorKind, McpFailure
from backend.modules.mcp.metrics import schema_bytes, tool_catalog_size
from backend.modules.mcp.policy import require_remote
from backend.modules.mcp.registry import (
    Server,
    enabled,
    executable_tool,
    tool_id,
    tool_revision_hash,
    tool_scopes_allowed,
    tool_timeout,
)
from backend.modules.mcp.service import McpService
from backend.modules.platform.service import PlatformConfigService

MAX_MCP_TOOLS = 32
MAX_MODEL_SCHEMA_BYTES = 128 * 1024
_AI_ERROR_KIND = {
    McpErrorKind.AUTH_REQUIRED: AiErrorKind.AUTHENTICATION,
    McpErrorKind.FORBIDDEN: AiErrorKind.AUTHENTICATION,
    McpErrorKind.RATE_LIMITED: AiErrorKind.RATE_LIMIT,
    McpErrorKind.TIMEOUT: AiErrorKind.TIMEOUT,
    McpErrorKind.UNAVAILABLE: AiErrorKind.TRANSIENT,
    McpErrorKind.INVALID_ARGUMENTS: AiErrorKind.INVALID_REQUEST,
    McpErrorKind.STALE_CATALOG: AiErrorKind.INVALID_REQUEST,
}


class RemoteArguments(RootModel[dict[str, Any]]):
    pass


class RemoteResult(RootModel[dict[str, Any]]):
    pass


def handler(owner: str, cid: str, identifier: str, fingerprint: str):
    async def execute(payload: RemoteArguments, context: ToolExecutionContext) -> dict:
        if (
            context.user_id != owner
            or context.tenant_id != owner
            or context.organization_id is not None
            or context.project_id is not None
            or context.document_ids
            or "ai.tool.read" not in context.permissions
        ):
            raise ToolExecutionDenied("MCP personal connection access denied")
        try:
            async with SessionLocal() as db:
                await PlatformConfigService(db).ensure_module_enabled("ai")
                result = await McpService(db).execute(
                    owner,
                    cid,
                    identifier,
                    payload.root,
                    context.run_id,
                    expected_descriptor_hash=fingerprint,
                    idempotency_key=context.idempotency_key,
                )
                return {**result, "connection_id": cid, "tool_id": identifier}
        except McpFailure as exc:
            raise AiProviderError(
                exc.detail,
                kind=_AI_ERROR_KIND.get(exc.reason, AiErrorKind.PROVIDER),
                provider_key="mcp",
                status_code=exc.status_code,
                retryable=exc.reason
                in {McpErrorKind.RATE_LIMITED, McpErrorKind.TIMEOUT, McpErrorKind.UNAVAILABLE},
                reason=exc.reason.value,
            ) from None
        except HTTPException as exc:
            kind = {
                403: AiErrorKind.AUTHENTICATION,
                429: AiErrorKind.RATE_LIMIT,
                503: AiErrorKind.TRANSIENT,
                504: AiErrorKind.TIMEOUT,
            }.get(exc.status_code, AiErrorKind.INVALID_REQUEST)
            raise AiProviderError(
                "MCP execution unavailable or not authorized",
                kind=kind,
                provider_key="mcp",
                status_code=exc.status_code,
                retryable=kind
                in {AiErrorKind.RATE_LIMIT, AiErrorKind.TRANSIENT, AiErrorKind.TIMEOUT},
            ) from exc

    return execute


def _select_tools(
    candidates: list[tuple[str, str, int]],
    prompt: str,
    *,
    tool_limit: int,
    byte_limit: int,
    required: bool = False,
    metadata: dict[tuple[str, str], dict[str, str]] | None = None,
) -> list[tuple[str, str, int]]:
    def terms(value: str) -> set[str]:
        normalized = unicodedata.normalize("NFKC", value.casefold())
        normalized = re.sub(r"[\W_]+", " ", normalized, flags=re.UNICODE)
        return {term for term in re.findall(r"\w+", normalized, flags=re.UNICODE) if term}

    prompt_terms = terms(prompt)
    ranks: Counter[str] = Counter()
    ranked = []
    for connection, name, size in sorted(candidates):
        trusted = metadata.get((connection, name), {}) if metadata else {}
        searchable = " ".join(
            [
                name,
                trusted.get("server_name", ""),
                trusted.get("server_description", ""),
                trusted.get("administrator_keywords", ""),
            ]
        )
        name_terms = terms(searchable)
        relevance = len(prompt_terms & name_terms)
        if prompt_terms and all(term in searchable.casefold() for term in prompt_terms):
            relevance += 2
        ranked.append((-relevance, ranks[connection], connection, name, size))
        ranks[connection] += 1
    selected = []
    for _, _, connection, name, size in sorted(ranked):
        if len(selected) >= tool_limit or size > byte_limit:
            continue
        selected.append((connection, name, size))
        byte_limit -= size
    if required and len(selected) != len(candidates):
        raise HTTPException(
            422, "Requested tools exceed the model catalog budget; select fewer tools"
        )
    return selected


def _provider_definition_size(
    *,
    identifier: str,
    server: Server,
    item: dict,
    model_schema: dict,
) -> int:
    definition = {
        "name": identifier,
        "description": (
            f"External read-only MCP tool: destination={server.name}/{item['name']}; "
            f"account={{connection}}. " + server.description
        ),
        "parameters": model_schema,
        "version": item.get("version", 1),
    }
    return len(json.dumps(definition, separators=(",", ":"), ensure_ascii=True).encode())


def _register_tool(
    registry: TypedToolRegistry, *, owner: str, cid: str, server: Server, item: dict
) -> str | None:
    identifier = tool_id(cid, item)
    model_schema = model_facing_schema(item["schema"])
    if model_schema is None:
        return None
    registry.register(
        ToolDefinition(
            identifier=identifier,
            version=item.get("version", 1),
            description=(
                f"External read-only MCP tool: destination={server.name}/{item['name']}; "
                f"account={cid}. " + server.description
            ),
            required_permissions=frozenset({"ai.tool.read"}),
            allowed_tenants=frozenset({owner}),
            external=True,
            destination_id=cid,
            origin=ToolOrigin.MCP,
            side_effect=ToolSideEffect.READ_ONLY,
            timeout_seconds=tool_timeout(server, item["name"]),
        ),
        input_model=RemoteArguments,
        output_model=RemoteResult,
        handler=handler(owner, cid, identifier, tool_revision_hash(item, server.endpoint_hash)),
        input_schema_override=model_schema,
    )
    return identifier


async def register_mcp_tools(  # noqa: C901, PLR0912, PLR0913, PLR0915
    registry: TypedToolRegistry,
    owner: str,
    *,
    server_name: str | None = None,
    connection_id: str | None = None,
    organization_id: str | None = None,
    allowed_ids: set[str] | None = None,
    expected_fingerprints: dict[str, str] | None = None,
    prompt: str = "",
    tool_limit: int = MAX_MCP_TOOLS,
    required_ids: set[str] | None = None,
) -> list[str]:
    if allowed_ids is not None and len(allowed_ids) > min(MAX_MCP_TOOLS, tool_limit):
        raise HTTPException(422, "Too many requested MCP tools")
    if organization_id is not None:
        if connection_id is not None or allowed_ids is not None:
            raise HTTPException(403, "Personal MCP connection unavailable in organization scope")
        return []
    if not enabled() or not allows_external_tools(current_policy(), read_only=True):
        if allowed_ids or connection_id is not None:
            raise HTTPException(403, "MCP tools are disabled by capability or processing policy")
        return []
    async with SessionLocal() as db:
        await PlatformConfigService(db).ensure_module_enabled("ai")
        svc = McpService(db)
        servers = await svc.catalog()
        rows = (
            [await svc.preflight(owner, connection_id)]
            if connection_id is not None
            else await svc.repo.connected(owner, servers.keys())
        )
        candidates: dict[tuple[str, str], tuple[Server, dict]] = {}
        sizes = []
        matched_ids = set()
        tool_metadata: dict[tuple[str, str], dict[str, str]] = {}
        for row, scopes in rows:
            if row.status != "connected" or (
                server_name is not None and row.server_name != server_name
            ):
                continue
            server = servers.get(row.server_name)
            if not server or server.endpoint_hash != row.endpoint_hash:
                continue
            for item in row.catalog:
                identifier = tool_id(row.id, item)
                if allowed_ids is not None and identifier not in allowed_ids:
                    continue
                if (
                    identifier not in row.approved
                    or not executable_tool(server, item)
                    or not tool_scopes_allowed(server, item["name"], scopes)
                ):
                    continue
                try:
                    check_schema(item["schema"])
                    model_schema = model_facing_schema(item["schema"])
                except (KeyError, TypeError, ValueError, SchemaError):
                    continue
                if model_schema is None:
                    continue
                if expected_fingerprints is not None and expected_fingerprints.get(
                    identifier
                ) != tool_revision_hash(item, server.endpoint_hash):
                    raise HTTPException(
                        409, "MCP tool revision changed; recreate the agent definition"
                    )
                name = item["name"]
                candidates[row.id, name] = (server, item)
                matched_ids.add(identifier)
                tool_metadata[row.id, name] = {
                    "server_name": server.name,
                    "server_description": server.description,
                }
                size = _provider_definition_size(
                    identifier=identifier,
                    server=server,
                    item=item,
                    model_schema=model_schema,
                )
                sizes.append((row.id, name, size))
        if allowed_ids is not None and matched_ids != allowed_ids:
            raise HTTPException(409, "MCP workflow tools are no longer authorized")
        native_bytes = sum(
            len(
                json.dumps(
                    definition,
                    separators=(",", ":"),
                    ensure_ascii=True,
                    allow_nan=False,
                ).encode()
            )
            for definition in registry.schemas()
        )
        required_sizes = [
            entry
            for entry in sizes
            if tool_id(entry[0], candidates[entry[0], entry[1]][1]) in (required_ids or set())
        ]
        if required_ids and not required_ids <= matched_ids:
            raise HTTPException(409, "Required MCP tools are no longer authorized")
        selected = _select_tools(
            required_sizes,
            prompt,
            tool_limit=min(MAX_MCP_TOOLS, tool_limit),
            byte_limit=max(0, MAX_MODEL_SCHEMA_BYTES - native_bytes),
            required=True,
        )
        selected += _select_tools(
            [entry for entry in sizes if entry not in required_sizes],
            prompt,
            tool_limit=max(0, min(MAX_MCP_TOOLS, tool_limit) - len(selected)),
            byte_limit=max(
                0, MAX_MODEL_SCHEMA_BYTES - native_bytes - sum(s for _, _, s in selected)
            ),
            required=allowed_ids is not None,
            metadata=tool_metadata,
        )
        schema_bytes.observe(sum(size for _, _, size in selected))
        tool_catalog_size.observe(len(registry.registered_identifiers()) + len(selected))
        registered: list[str] = []
        for cid, name, _ in selected:
            server, item = candidates[cid, name]
            identifier = _register_tool(registry, owner=owner, cid=cid, server=server, item=item)
            if identifier is not None:
                registered.append(identifier)
        return registered


async def validate_mcp_tool_ids(
    db: AsyncSession, owner: str, requested: list[str]
) -> dict[str, str]:
    """Validate opaque MCP IDs against current personal consent, without parsing IDs."""
    require_remote()
    if not requested or len(requested) != len(set(requested)) or len(requested) > MAX_MCP_TOOLS:
        raise HTTPException(422, "MCP tool IDs must be unique and bounded")
    service = McpService(db)
    catalog = await service.catalog()
    matches: dict[str, str] = {}
    fingerprints: dict[str, str] = {}
    for row, scopes in await service.repo.connected(owner, catalog.keys()):
        if row.status != "connected":
            continue
        server = catalog.get(row.server_name)
        if server is None or server.endpoint_hash != row.endpoint_hash:
            continue
        for item in row.catalog:
            identifier = tool_id(row.id, item)
            if (
                identifier in row.approved
                and executable_tool(server, item)
                and tool_scopes_allowed(server, item["name"], scopes)
            ):
                try:
                    check_schema(item["schema"])
                except (KeyError, TypeError, ValueError, SchemaError):
                    continue
                matches[identifier] = row.id
                fingerprints[identifier] = tool_revision_hash(item, server.endpoint_hash)
    missing = set(requested).difference(matches)
    if missing:
        raise HTTPException(409, "MCP tool is unknown, foreign, revoked, or stale")
    if len({matches[item] for item in requested}) != 1:
        raise HTTPException(422, "MCP workflows must use one personal connection")
    return {identifier: fingerprints[identifier] for identifier in requested}
