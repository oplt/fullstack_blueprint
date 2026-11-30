"""Adapt approved remote JSON schemas to the existing typed tool registry."""

from typing import Any

from fastapi import HTTPException
from pydantic import RootModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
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
from backend.modules.mcp.policy import require_remote
from backend.modules.mcp.registry import descriptor_hash, enabled, tool_id
from backend.modules.mcp.service import McpService
from backend.modules.platform.service import PlatformConfigService

MAX_MCP_TOOLS = 32


class RemoteArguments(RootModel[dict[str, Any]]):
    pass


class RemoteResult(RootModel[dict[str, Any]]):
    pass


def handler(owner: str, cid: str, identifier: str, fingerprint: str):
    async def execute(payload: RemoteArguments, context: ToolExecutionContext) -> dict:
        if (
            context.user_id != owner
            or context.tenant_id != owner
            or "ai.tool.read" not in context.permissions
        ):
            raise ToolExecutionDenied("MCP personal connection access denied")
        try:
            async with SessionLocal() as db:
                await PlatformConfigService(db).ensure_module_enabled("ai")
                return await McpService(db).execute(
                    owner,
                    cid,
                    identifier,
                    payload.root,
                    context.run_id,
                    expected_descriptor_hash=fingerprint,
                )
        except HTTPException as exc:
            raise AiProviderError(
                "MCP execution unavailable or not authorized",
                kind=AiErrorKind.INVALID_REQUEST,
                provider_key="mcp",
            ) from exc

    return execute


async def register_mcp_tools(  # noqa: C901
    registry: TypedToolRegistry,
    owner: str,
    *,
    server_name: str | None = None,
    connection_id: str | None = None,
    allowed_ids: set[str] | None = None,
    expected_fingerprints: dict[str, str] | None = None,
) -> list[str]:
    if not enabled() or not allows_external_tools(current_policy(), read_only=True):
        if allowed_ids:
            raise HTTPException(403, "MCP tools are disabled by capability or processing policy")
        return []
    async with SessionLocal() as db:
        await PlatformConfigService(db).ensure_module_enabled("ai")
        svc = McpService(db)
        servers = await svc.catalog()
        ids = []
        for row in await svc.repo.list(owner):
            if (
                row.status != "connected"
                or (server_name is not None and row.server_name != server_name)
                or (connection_id is not None and row.id != connection_id)
            ):
                continue
            server = servers.get(row.server_name)
            if not server or server.endpoint_hash != row.endpoint_hash:
                continue
            for item in row.catalog:
                identifier = tool_id(row.id, item)
                if allowed_ids is not None and identifier not in allowed_ids:
                    continue
                if identifier not in row.approved or item["name"] not in server.read_only_tools:
                    continue
                fingerprint = descriptor_hash(item)
                if (
                    expected_fingerprints is not None
                    and expected_fingerprints.get(identifier) != fingerprint
                ):
                    raise HTTPException(
                        409, "MCP tool revision changed; recreate the agent definition"
                    )
                if len(ids) >= MAX_MCP_TOOLS:
                    return ids
                registry.register(
                    ToolDefinition(
                        identifier=identifier,
                        version=item.get("version", 1),
                        description=(
                            f"External read-only tool {server.name}/{item['name']}. "
                            f"{server.description}"
                        ),
                        required_permissions=frozenset({"ai.tool.read"}),
                        allowed_tenants=frozenset({owner}),
                        external=True,
                        origin=ToolOrigin.MCP,
                        side_effect=ToolSideEffect.READ_ONLY,
                        timeout_seconds=settings.AI_MCP_CALL_TIMEOUT_SECONDS,
                    ),
                    input_model=RemoteArguments,
                    output_model=RemoteResult,
                    handler=handler(owner, row.id, identifier, fingerprint),
                    input_schema_override=item["schema"],
                )
                ids.append(identifier)
        if allowed_ids is not None and set(ids) != allowed_ids:
            raise HTTPException(409, "MCP workflow tools are no longer authorized")
        return ids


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
    for row in await service.repo.list(owner):
        if row.status != "connected":
            continue
        server = catalog.get(row.server_name)
        if server is None or server.endpoint_hash != row.endpoint_hash:
            continue
        for item in row.catalog:
            identifier = tool_id(row.id, item)
            if identifier in row.approved and item["name"] in server.read_only_tools:
                matches[identifier] = row.id
                fingerprints[identifier] = descriptor_hash(item)
    missing = set(requested).difference(matches)
    if missing:
        raise HTTPException(409, "MCP tool is unknown, foreign, revoked, or stale")
    if len({matches[item] for item in requested}) != 1:
        raise HTTPException(422, "MCP workflows must use one personal connection")
    return {identifier: fingerprints[identifier] for identifier in requested}
