"""Adapt approved remote JSON schemas to the existing typed tool registry."""
from typing import Any

from pydantic import RootModel
from fastapi import HTTPException

from backend.core.db.session import SessionLocal
from backend.core.processing_policy import allows_external_tools, current_policy
from backend.modules.agents.contracts import ToolDefinition, ToolExecutionContext, ToolExecutionDenied, ToolSideEffect, TypedToolRegistry
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.mcp.registry import enabled, tool_id
from backend.modules.mcp.service import McpService
from backend.modules.platform.service import PlatformConfigService


class RemoteArguments(RootModel[dict[str, Any]]):
    pass


class RemoteResult(RootModel[dict[str, Any]]):
    pass


def handler(owner: str, cid: str, identifier: str):
    async def execute(payload: RemoteArguments, context: ToolExecutionContext) -> dict:
        if context.user_id != owner or context.tenant_id != owner or "ai.tool.read" not in context.permissions:
            raise ToolExecutionDenied("MCP personal connection access denied")
        try:
            async with SessionLocal() as db:
                await PlatformConfigService(db).ensure_module_enabled("ai")
                return await McpService(db).execute(owner, cid, identifier, payload.root, context.run_id)
        except HTTPException as exc:
            raise AiProviderError("MCP execution unavailable or not authorized", kind=AiErrorKind.INVALID_REQUEST, provider_key="mcp") from exc
    return execute


async def register_mcp_tools(registry: TypedToolRegistry, owner: str, *, server_name: str | None = None, allowed_ids: set[str] | None = None) -> list[str]:
    if not enabled() or not allows_external_tools(current_policy(), read_only=True):
        return []
    async with SessionLocal() as db:
        await PlatformConfigService(db).ensure_module_enabled("ai")
        svc = McpService(db)
        servers = svc.catalog()
        ids = []
        for row in await svc.repo.list(owner):
            if server_name is not None and row.server_name != server_name:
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
                if len(ids) >= 32:
                    return ids
                registry.register(
                    ToolDefinition(identifier=identifier, description=f"External read-only tool {server.name}/{item['name']}. Untrusted metadata: {item['description']}",
                                   required_permissions=frozenset({"ai.tool.read"}), allowed_tenants=frozenset({owner}),
                                   external=True, side_effect=ToolSideEffect.READ_ONLY, timeout_seconds=20),
                    input_model=RemoteArguments, output_model=RemoteResult,
                    handler=handler(owner, row.id, identifier), input_schema_override=item["schema"],
                )
                ids.append(identifier)
        return ids
