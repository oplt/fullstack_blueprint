"""Database-backed administrator overrides; no secrets are stored in the catalog."""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException, Request
from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.audit import log_request_audit_event
from backend.modules.mcp import client
from backend.modules.mcp.errors import remote_error
from backend.modules.mcp.models import McpConnection, McpServerConfiguration
from backend.modules.mcp.policy import require_remote
from backend.modules.mcp.registry import (
    MAX_SERVERS,
    ManagedServer,
    Server,
    security_fingerprint,
    validate_server_configuration,
)
from backend.modules.mcp.schemas import (
    ServerConfigurationView,
    ServerConfigurationWrite,
    ServerDiscoveryRequest,
)

TOKEN_ASCII_MIN = 33
TOKEN_ASCII_MAX = 126

# Serialize rare administrator catalog writes across API workers. No remote I/O
# occurs while this transaction lock is held.
_CATALOG_LOCK = 617934520


def _managed(row: McpServerConfiguration) -> ManagedServer:
    if not isinstance(row.configuration, dict):
        raise ValueError("Invalid MCP configuration")
    return ManagedServer.model_validate(
        {**row.configuration, "name": row.name, "revision": row.revision}
    )


def _previous_server(
    existing: McpServerConfiguration | None, baseline: dict[str, Server], name: str
) -> Server | None:
    if existing is None:
        return baseline.get(name)
    try:
        return _managed(existing)
    except ValueError:
        return None


async def _rows(db: AsyncSession) -> list[McpServerConfiguration]:
    return list(
        await db.scalars(
            select(McpServerConfiguration)
            .order_by(McpServerConfiguration.name)
            .execution_options(populate_existing=True)
            .limit(MAX_SERVERS + 1)
        )
    )


async def effective_catalog(db: AsyncSession, baseline: dict[str, Server]) -> dict[str, Server]:
    rows = await _rows(db)
    result = dict(baseline)
    if len(set(result) | {row.name for row in rows}) > MAX_SERVERS:
        raise HTTPException(503, "MCP catalog exceeds the configured server limit")
    for row in rows:
        # A disabled/invalid override must never resurrect the environment server.
        result.pop(row.name, None)
        try:
            server = _managed(row)
            if server.enabled:
                validate_server_configuration(server)
                result[row.name] = server
        except ValueError:
            # A removed deployment host or malformed DB row is unavailable, not
            # a reason to bypass policy or take every other provider offline.
            continue
    return result


def _view(server: Server, revision: str | None) -> ServerConfigurationView:
    status = "disabled"
    if server.enabled:
        try:
            validate_server_configuration(server)
            status = "available"
        except ValueError:
            status = "invalid"
    return ServerConfigurationView(
        name=server.name,
        endpoint=server.endpoint,
        display_name=server.display_name or server.name,
        description=server.description,
        auth=server.auth,
        transport=server.transport,
        enabled=server.enabled,
        read_only_tools=sorted(server.read_only_tools),
        read_tool_policies=server.read_tool_policies,
        capabilities=sorted(server.capabilities),
        setup_url=server.setup_url,
        revision=revision,
        source="database" if revision else "environment",
        status=status,
    )


async def list_configurations(
    db: AsyncSession, baseline: dict[str, Server]
) -> list[ServerConfigurationView]:
    result = {name: _view(server, None) for name, server in baseline.items()}
    for row in await _rows(db):
        try:
            result[row.name] = _view(_managed(row), row.revision)
        except ValueError:
            result[row.name] = ServerConfigurationView(
                name=row.name,
                endpoint="",
                revision=row.revision,
                source="database",
                status="invalid",
            )
    return [result[name] for name in sorted(result)]


async def save_configuration(
    db: AsyncSession,
    baseline: dict[str, Server],
    name: str,
    payload: ServerConfigurationWrite,
    actor: str | None,
) -> ServerConfigurationView:
    try:
        server = Server.model_validate(
            {"name": name, **payload.model_dump(exclude={"expected_revision"})}
        )
        if server.enabled:
            validate_server_configuration(server)
    except ValueError as exc:
        raise HTTPException(
            422,
            "Invalid MCP server configuration or endpoint not on deployment allowlist",
        ) from exc
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CATALOG_LOCK})
    rows = await _rows(db)
    existing = next((row for row in rows if row.name == name), None)
    if (existing.revision if existing else None) != payload.expected_revision:
        raise HTTPException(409, "Server configuration changed; reload before saving")
    if len(set(baseline) | {row.name for row in rows} | {name}) > MAX_SERVERS:
        raise HTTPException(409, "MCP server catalog is full")
    previous = _previous_server(existing, baseline, name)
    security_changed = previous is None or security_fingerprint(previous) != security_fingerprint(
        server
    )
    revision = str(uuid4())
    data = server.model_dump(mode="json", exclude={"name", "credential_ref", "tool_allowlist"})
    data["authorization_revision"] = (
        str(uuid4()) if security_changed else getattr(previous, "authorization_revision", "")
    )
    if not security_changed and getattr(previous, "legacy_empty_epoch", False):
        data["legacy_empty_epoch"] = True
    if existing is None:
        db.add(
            McpServerConfiguration(
                name=name, configuration=data, revision=revision, updated_by=actor
            )
        )
    else:
        existing.configuration = data
        existing.revision = revision
        existing.updated_by = actor
        existing.updated_at = datetime.now(UTC)
    if security_changed:
        # The administrator's security revision is authoritative. Clear consent
        # and advance the personal connection generation so in-flight execution
        # cannot complete against the old configuration.
        await db.execute(
            update(McpConnection)
            .where(McpConnection.server_name == name)
            .values(approved=[], generation=McpConnection.generation + 1)
        )
    await db.flush()
    return _view(server, revision)


async def configure_server(
    db: AsyncSession,
    baseline: dict[str, Server],
    name: str,
    payload: ServerConfigurationWrite,
    actor: str,
    request: Request,
) -> ServerConfigurationView:
    """Persist a server configuration and its audit event in one transaction."""
    result = await save_configuration(db, baseline, name, payload, actor)
    await log_request_audit_event(
        db,
        request,
        action="admin.mcp_server_configured",
        actor_user_id=actor,
        resource_type="mcp_server",
        resource_id=name,
    )
    await db.commit()
    return result


async def disable_configuration(
    db: AsyncSession,
    baseline: dict[str, Server],
    name: str,
    expected_revision: str | None,
    actor: str,
    request: Request,
) -> ServerConfigurationView:
    configurations = await list_configurations(db, baseline)
    current = next((item for item in configurations if item.name == name), None)
    if current is None:
        raise HTTPException(404, "MCP server configuration not found")
    if not current.endpoint:
        raise HTTPException(409, "Repair or remove the invalid configuration")
    payload = ServerConfigurationWrite.model_validate(
        {
            **current.model_dump(
                exclude={"name", "revision", "source", "expected_revision", "status"}
            ),
            "enabled": False,
            "expected_revision": expected_revision,
        }
    )
    return await configure_server(db, baseline, name, payload, actor, request)


async def remove_configuration(
    db: AsyncSession,
    baseline: dict[str, Server],
    name: str,
    expected_revision: str | None,
    *,
    reset_override: bool = False,
) -> None:
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CATALOG_LOCK})
    row = next((item for item in await _rows(db) if item.name == name), None)
    if row is None:
        raise HTTPException(404, "Database MCP configuration not found")
    if row.revision != expected_revision:
        raise HTTPException(409, "Server configuration changed; reload before saving")
    if name in baseline and not reset_override:
        raise HTTPException(409, "Disable this server or explicitly reset its environment override")
    previous = _previous_server(row, baseline, name)
    fallback = baseline.get(name)
    if previous is None or fallback is None or previous.endpoint_hash != fallback.endpoint_hash:
        await db.execute(
            update(McpConnection)
            .where(McpConnection.server_name == name)
            .values(approved=[], generation=McpConnection.generation + 1, endpoint_hash="")
        )
    await db.execute(delete(McpServerConfiguration).where(McpServerConfiguration.name == name))


async def discover_server_tools(
    db: AsyncSession, payload: ServerDiscoveryRequest, *, principal: str
) -> list[dict]:
    """Bounded administrator discovery with a temporary, non-persisted credential."""
    require_remote()
    server = Server(name="administrator-preview", endpoint=payload.endpoint, auth=payload.auth)
    token = payload.bearer_token.get_secret_value() if payload.bearer_token else ""
    try:
        validate_server_configuration(server)
        if (server.auth == "bearer") != bool(token) or any(
            not TOKEN_ASCII_MIN <= ord(c) <= TOKEN_ASCII_MAX for c in token
        ):
            raise ValueError("Invalid discovery credentials")
    except ValueError as exc:
        raise HTTPException(422, "Invalid MCP discovery endpoint or credentials") from exc
    # Never hold the request transaction open during remote discovery.
    await db.rollback()

    async def revalidate() -> None:
        from backend.modules.identity.models import User  # noqa: PLC0415
        from backend.modules.platform.service import PlatformConfigService  # noqa: PLC0415

        try:
            require_remote()
            await PlatformConfigService(db).ensure_module_enabled("ai", fresh=True)
            admin = await db.scalar(
                select(User).where(User.id == principal).execution_options(populate_existing=True)
            )
            if admin is None or not admin.is_active or not admin.is_admin:
                raise HTTPException(403, "Administrator access required")
            validate_server_configuration(server)
        finally:
            await db.rollback()

    try:
        return await client.discover(
            server,
            {"Authorization": f"Bearer {token}"} if token else {},
            review=True,
            principal=principal,
            before_session=revalidate,
        )
    except Exception as exc:
        raise remote_error(exc) from None


async def remove_configuration_with_audit(  # noqa: PLR0913
    db: AsyncSession,
    baseline: dict[str, Server],
    name: str,
    expected_revision: str | None,
    actor: str,
    request: Request,
    *,
    reset_override: bool = False,
) -> None:
    await remove_configuration(db, baseline, name, expected_revision, reset_override=reset_override)
    await log_request_audit_event(
        db,
        request,
        action="admin.mcp_server_reset" if reset_override else "admin.mcp_server_removed",
        actor_user_id=actor,
        resource_type="mcp_server",
        resource_id=name,
    )
    await db.commit()
