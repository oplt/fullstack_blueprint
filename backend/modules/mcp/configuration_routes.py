"""Deployment-scoped admin catalog; user tokens stay in personal connect APIs."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.admin.dependencies import get_admin_user
from backend.modules.identity.models import User
from backend.modules.mcp.configuration import (
    configure_server,
    disable_configuration,
    discover_server_tools,
    list_configurations,
    remove_configuration_with_audit,
)
from backend.modules.mcp.registry import descriptor_hash, enabled, servers
from backend.modules.mcp.schemas import (
    DiscoveredTool,
    ServerConfigurationView,
    ServerConfigurationWrite,
    ServerDiscoveryRequest,
    ServerRevisionRequest,
)
from backend.modules.platform.service import PlatformConfigService

router = APIRouter(prefix="/admin/servers")


async def _baseline(db: AsyncSession):
    if not enabled():
        raise HTTPException(404, "MCP is disabled")
    await PlatformConfigService(db).ensure_module_enabled("ai")
    try:
        return servers(for_review=True)
    except ValueError as exc:
        raise HTTPException(503, "Invalid deployment MCP configuration") from exc


@router.get("", response_model=list[ServerConfigurationView])
async def get_configurations(
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(get_admin_user),
):
    return await list_configurations(db, await _baseline(db))


@router.put("/{name}", response_model=ServerConfigurationView)
async def put_configuration(
    name: str,
    payload: ServerConfigurationWrite,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    actor = admin.id
    return await configure_server(db, await _baseline(db), name, payload, actor, request)


@router.post("/discover", response_model=list[DiscoveredTool])
async def discover_configuration(
    payload: ServerDiscoveryRequest,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    await _baseline(db)
    tools = await discover_server_tools(db, payload, principal=admin.id)
    return [
        DiscoveredTool(
            name=t["name"],
            description=t["description"],
            input_schema=t["schema"],
            output_schema=t.get("output_schema"),
            fingerprint=descriptor_hash(t),
        )
        for t in tools
    ]


@router.get("/{name}", response_model=ServerConfigurationView)
async def get_configuration(
    name: str,
    db: AsyncSession = Depends(get_db),
    _admin: User = Depends(get_admin_user),
):
    rows = await list_configurations(db, await _baseline(db))
    current = next((row for row in rows if row.name == name), None)
    if current is None:
        raise HTTPException(404, "MCP server configuration not found")
    return current


@router.post("/{name}/disable", response_model=ServerConfigurationView)
async def disable_server(
    name: str,
    payload: ServerRevisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    return await disable_configuration(
        db, await _baseline(db), name, payload.expected_revision, admin.id, request
    )


async def _remove(name, payload, request, db, admin, *, reset_override=False):
    await remove_configuration_with_audit(
        db,
        await _baseline(db),
        name,
        payload.expected_revision,
        admin.id,
        request,
        reset_override=reset_override,
    )
    return Response(status_code=204)


@router.delete("/{name}", status_code=204)
async def delete_configuration(
    name: str,
    payload: ServerRevisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    return await _remove(name, payload, request, db, admin)


@router.post("/{name}/reset", status_code=204)
async def reset_configuration(
    name: str,
    payload: ServerRevisionRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_admin_user),
):
    return await _remove(name, payload, request, db, admin, reset_override=True)
