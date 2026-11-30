"""Database-backed administrator overrides; no secrets are stored in the catalog."""

from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.mcp.models import McpServerConfiguration
from backend.modules.mcp.registry import MAX_SERVERS, ManagedServer, Server, _cached_servers
from backend.modules.mcp.schemas import ServerConfigurationView, ServerConfigurationWrite

# Serialize rare administrator catalog writes across API workers. No remote I/O
# occurs while this transaction lock is held.
_CATALOG_LOCK = 617934520


def _managed(row: McpServerConfiguration) -> ManagedServer:
    return ManagedServer.model_validate({**row.configuration, "name": row.name, "revision": row.revision})


def _validate(server: Server) -> None:
    """Use exactly the existing allowlist and HTTPS validation logic."""
    url = urlsplit(server.endpoint)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("Invalid MCP HTTPS endpoint")
    if server.setup_url:
        setup = urlsplit(server.setup_url)
        if setup.scheme != "https" or not setup.hostname or setup.username or setup.password:
            raise ValueError("Invalid MCP setup URL")
    _cached_servers(
        True,
        '[' + server.model_dump_json(exclude={"revision"}) + ']',
        tuple(settings.AI_MCP_ALLOWED_HOSTS),
    )


async def _rows(db: AsyncSession) -> list[McpServerConfiguration]:
    return list(await db.scalars(
        select(McpServerConfiguration)
        .order_by(McpServerConfiguration.name)
        .execution_options(populate_existing=True)
        .limit(MAX_SERVERS + 1)
    ))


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
                _validate(server)
                result[row.name] = server
        except ValueError:
            # A removed deployment host or malformed DB row is unavailable, not
            # a reason to bypass policy or take every other provider offline.
            continue
    return result


def _view(server: Server, revision: str | None) -> ServerConfigurationView:
    return ServerConfigurationView(
        name=server.name,
        endpoint=server.endpoint,
        display_name=server.display_name or server.name,
        description=server.description,
        auth=server.auth,
        transport=server.transport,
        enabled=server.enabled,
        read_only_tools=sorted(server.read_only_tools),
        capabilities=sorted(server.capabilities),
        setup_url=server.setup_url,
        revision=revision,
        source="database" if revision else "environment",
    )


async def list_configurations(db: AsyncSession, baseline: dict[str, Server]) -> list[ServerConfigurationView]:
    result = {name: _view(server, None) for name, server in baseline.items()}
    for row in await _rows(db):
        result[row.name] = _view(_managed(row), row.revision)
    return [result[name] for name in sorted(result)]


async def save_configuration(
    db: AsyncSession,
    baseline: dict[str, Server],
    name: str,
    payload: ServerConfigurationWrite,
    actor: str | None,
) -> ServerConfigurationView:
    try:
        server = Server.model_validate({"name": name, **payload.model_dump(exclude={"expected_revision"})})
        _validate(server)
    except ValueError as exc:
        raise HTTPException(422, "Invalid MCP server configuration or endpoint not on deployment allowlist") from exc
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _CATALOG_LOCK})
    rows = await _rows(db)
    existing = next((row for row in rows if row.name == name), None)
    if (existing.revision if existing else None) != payload.expected_revision:
        raise HTTPException(409, "Server configuration changed; reload before saving")
    if len(set(baseline) | {row.name for row in rows} | {name}) > MAX_SERVERS:
        raise HTTPException(409, "MCP server catalog is full")
    revision = str(uuid4())
    data = server.model_dump(mode="json", exclude={"name", "credential_ref", "tool_allowlist"})
    if existing is None:
        db.add(McpServerConfiguration(name=name, configuration=data, revision=revision, updated_by=actor))
    else:
        existing.configuration = data
        existing.revision = revision
        existing.updated_by = actor
        existing.updated_at = datetime.now(UTC)
    await db.flush()
    return _view(server, revision)
