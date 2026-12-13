from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_principal,
)
from backend.modules.identity.public import Principal
from backend.modules.mcp.configuration_routes import (
    router as configuration_router,
)
from backend.modules.mcp.registry import enabled
from backend.modules.mcp.schemas import (
    AuditPage,
    AuditView,
    ConnectionPage,
    ConnectionView,
    ConnectRequest,
    CredentialUpdateRequest,
    ServerView,
    ToolConsent,
)
from backend.modules.mcp.service import McpService


async def require_personal_context(
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> None:
    if organization_id is not None:
        raise HTTPException(403, "Organization-owned MCP integrations are not available")


router = APIRouter(dependencies=[Depends(require_personal_context)])

router.include_router(configuration_router)


async def service(db: AsyncSession = Depends(get_db)) -> McpService:
    if not enabled():
        raise HTTPException(404, "MCP is disabled")
    return McpService(db)


@router.get("/servers", response_model=list[ServerView])
async def list_servers(
    _user: Principal = Depends(get_current_principal), svc: McpService = Depends(service)
):
    return await svc.server_views()


@router.get("/connections", response_model=list[ConnectionView])
async def list_connections(
    user: Principal = Depends(get_current_principal), svc: McpService = Depends(service)
):
    return await svc.list_connections(user.id)


@router.get("/connections/page", response_model=ConnectionPage)
async def connection_page(
    user: Principal = Depends(get_current_principal),
    svc: McpService = Depends(service),
    archived: bool = False,
    cursor: str | None = Query(None, max_length=64),
    limit: int = Query(20, ge=1, le=50),
):
    return await svc.connection_page(user.id, archived=archived, cursor=cursor, limit=limit)


@router.post("/connections", response_model=ConnectionView, status_code=201)
async def connect(
    payload: ConnectRequest,
    user: Principal = Depends(get_current_principal),
    svc: McpService = Depends(service),
    _organization_id: str | None = Depends(get_authorized_organization_id),
):
    return await svc.connect(user.id, payload)


@router.post("/connections/{cid}/discover", response_model=ConnectionView)
async def discover(
    cid: str,
    user: Principal = Depends(get_current_principal),
    svc: McpService = Depends(service),
    _organization_id: str | None = Depends(get_authorized_organization_id),
):
    return await svc.discover(user.id, cid)


@router.post("/connections/{cid}/test", response_model=ConnectionView)
async def test_connection(
    cid: str,
    user: Principal = Depends(get_current_principal),
    svc: McpService = Depends(service),
    _organization_id: str | None = Depends(get_authorized_organization_id),
):
    return await svc.test(user.id, cid)


@router.patch("/connections/{cid}/credentials", response_model=ConnectionView)
async def rotate_credentials(
    cid: str,
    payload: CredentialUpdateRequest,
    user: Principal = Depends(get_current_principal),
    svc: McpService = Depends(service),
    _organization_id: str | None = Depends(get_authorized_organization_id),
):
    return await svc.rotate_credentials(user.id, cid, payload)


@router.put("/connections/{cid}/tools", response_model=ConnectionView)
async def consent(
    cid: str,
    payload: ToolConsent,
    user: Principal = Depends(get_current_principal),
    svc: McpService = Depends(service),
    _organization_id: str | None = Depends(get_authorized_organization_id),
):
    return await svc.consent(user.id, cid, payload.tool_ids, payload.version)


@router.delete("/connections/{cid}", status_code=204)
async def disconnect(
    cid: str, user: Principal = Depends(get_current_principal), svc: McpService = Depends(service)
):
    await svc.disconnect(user.id, cid)


@router.get("/connections/{cid}/activity", response_model=list[AuditView])
async def activity(
    cid: str, user: Principal = Depends(get_current_principal), svc: McpService = Depends(service)
):
    return (await svc.activities(user.id, cid, cursor=None, limit=50)).items


@router.get("/connections/{cid}/activity/page", response_model=AuditPage)
async def activity_page(
    cid: str,
    user: Principal = Depends(get_current_principal),
    svc: McpService = Depends(service),
    cursor: str | None = Query(None, max_length=64),
    limit: int = Query(20, ge=1, le=50),
):
    return await svc.activities(user.id, cid, cursor=cursor, limit=limit)
