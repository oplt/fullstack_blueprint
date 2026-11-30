"""Administrator-curated server catalog. No user-provided URLs or headers."""

import hashlib
import json
from functools import lru_cache
from importlib.util import find_spec
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from backend.core.config import settings
from backend.core.safe_http import validate_url

MAX_SERVERS = 32


class Server(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    endpoint: str = Field(max_length=2048)
    enabled: bool = False
    transport: Literal["streamable_http"] = "streamable_http"
    auth: Literal["none", "bearer"] = "bearer"
    display_name: str | None = Field(default=None, max_length=120)
    description: str = Field(default="", max_length=500)
    setup_url: str | None = Field(default=None, max_length=2048)
    capabilities: frozenset[str] = Field(default_factory=frozenset, max_length=16)
    read_only_tools: frozenset[str] = Field(default_factory=frozenset, max_length=32)
    # Legacy configuration remains accepted but does not authorize any operation.
    tool_allowlist: frozenset[str] = frozenset()
    credential_ref: str | None = None

    @property
    def endpoint_hash(self) -> str:
        """Stable fingerprint for connection authorization.

        Cosmetic edits such as display name or description must not invalidate
        personal connections; endpoint, auth, transport, enabled state and the
        approved read-only tool set are security relevant.
        """
        return security_fingerprint(self)


def security_fingerprint(server: Server) -> str:
    return digest(
        {
            "endpoint": server.endpoint,
            "auth": server.auth,
            "transport": server.transport,
            "enabled": server.enabled,
            "read_only_tools": sorted(server.read_only_tools),
        }
    )


def validate_server_configuration(server: Server, *, allowed_hosts: set[str] | None = None) -> None:
    """Shared validation for environment, database and connection configurations."""
    parsed = urlsplit(server.endpoint)
    if parsed.query or parsed.fragment:
        raise ValueError("MCP endpoints must not contain query strings or fragments")
    if server.credential_ref:
        raise ValueError("Legacy credential_ref is not supported; create a personal connection")
    validate_url(
        server.endpoint,
        allowed_hosts=allowed_hosts
        if allowed_hosts is not None
        else set(settings.AI_MCP_ALLOWED_HOSTS),
        require_allowlist=True,
    )
    if server.setup_url:
        setup = urlsplit(server.setup_url)
        if setup.scheme != "https" or not setup.netloc or setup.username or setup.password:
            raise ValueError("MCP setup URLs must be HTTPS without credentials")


def enabled() -> bool:
    return bool(settings.AI_ENABLED and settings.AI_MCP_ENABLED and settings.INTEGRATIONS_ENABLED)


def validate_configuration() -> None:
    """Fail enabled deployments before accepting traffic; disabled deployments need no SDK."""
    if not enabled():
        return
    if find_spec("mcp") is None:
        raise RuntimeError("MCP configuration requires the optional mcp dependency extra")
    from backend.modules.integrations.credentials import mcp_credential_cipher  # noqa: PLC0415

    try:
        servers()
        mcp_credential_cipher()
    except Exception:
        raise RuntimeError(
            "Invalid MCP configuration; check server catalog and credential keys"
        ) from None


@lru_cache(maxsize=8)
def _cached_servers(
    enabled_flag: bool,
    payload: str,
    allowed_hosts: tuple[str, ...],
) -> tuple[tuple[str, Server], ...]:
    if not enabled_flag:
        return ()
    values = TypeAdapter(list[Server]).validate_json(payload or "[]")
    if len(values) > MAX_SERVERS or len({v.name for v in values}) != len(values):
        raise ValueError("Invalid MCP server catalog")
    result = {}
    for value in values:
        if not value.enabled:
            continue
        try:
            validate_server_configuration(value, allowed_hosts=set(allowed_hosts))
        except ValueError as exc:
            raise ValueError(f"Invalid MCP server {value.name}: {exc}") from exc
        result[value.name] = value
    return tuple(result.items())


def servers() -> dict[str, Server]:
    return dict(
        _cached_servers(
            enabled(),
            settings.AI_MCP_SERVERS_JSON or "",
            tuple(settings.AI_MCP_ALLOWED_HOSTS),
        )
    )


def clear_cache() -> None:
    """Clear the bounded process-local catalog cache after config reloads/tests."""
    _cached_servers.cache_clear()


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def tool_id(connection_id: str, descriptor: dict) -> str:
    return f"mcp_{connection_id.replace('-', '')}_{digest(descriptor['name'])[:24]}"


def descriptor_hash(descriptor: dict) -> str:
    """Executable metadata only; local revision fields never come from the server."""
    return digest({key: descriptor[key] for key in ("name", "description", "schema")})


def revision_catalog(catalog: list[dict], previous: list[dict]) -> list[dict]:
    old = {item["name"]: item for item in previous}
    result = []
    for item in catalog:
        prior = old.get(item["name"])
        version = prior.get("version", 1) if prior else 1
        if prior and descriptor_hash(prior) != descriptor_hash(item):
            version += 1
        result.append({**item, "version": version})
    return result


class ManagedServer(Server):
    revision: str = Field(min_length=1, max_length=36)
    authorization_revision: str = Field(default="", max_length=36)

    @property
    def endpoint_hash(self) -> str:
        return digest(
            {"configuration": security_fingerprint(self), "revision": self.authorization_revision}
        )
