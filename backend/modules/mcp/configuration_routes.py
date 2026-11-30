"""Admin-only MCP catalog endpoints; user tokens still go to existing connect API."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import log_request_audit_event
from backend.core.db.dependencies import get_db
from backend.modules.admin.dependencies import get_admin_user
from backend.modules.identity.models import User
from backend.modules.mcp.configuration import list_configurations, save_configuration
from backend.modules.mcp.registry import enabled, servers
from backend.modules.mcp.schemas import ServerConfigurationView, ServerConfigurationWrite
from backend.modules.platform.service import PlatformConfigService

router = APIRouter(prefix="/admin/servers")


async def _baseline(db: AsyncSession):
    if not enabled():
        raise HTTPException(404, "MCP is disabled")
    await PlatformConfigService(db).ensure_module_enabled("ai")
    try:
        return servers()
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
    result = await save_configuration(db, await _baseline(db), name, payload, actor)
    await log_request_audit_event(
        db, request, action="admin.mcp_server_configured", actor_user_id=actor,
        resource_type="mcp_server", resource_id=name,
    )
    await db.commit()
    return result
