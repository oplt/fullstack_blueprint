"""Administrator-curated server catalog. No user-provided URLs or headers."""

import hashlib
import json
import logging
from functools import lru_cache
from importlib.util import find_spec
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from backend.core.config import settings
from backend.core.safe_http import validate_url

MAX_SERVERS = 32
# Active accounts per owner scope (personal user or organization) and server.
MAX_ACCOUNTS_PER_SERVER = 4
FINGERPRINT_FORMAT = 2
BLOCKED_TOOL_NAMES = ("admin", "database", "filesystem", "file_system", "shell", "exec", "sudo")
logger = logging.getLogger(__name__)


class ReadToolPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: bool = True
    effect: Literal["read_only"] = "read_only"
    owner_scope: Literal["personal"] = "personal"
    data_class: Literal["external_query"] = "external_query"
    required_scopes: tuple[str, ...] = Field(default=(), max_length=16)
    timeout_seconds: float | None = Field(default=None, gt=0, le=300)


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
    read_tool_policies: dict[str, ReadToolPolicy] = Field(default_factory=dict, max_length=32)
    # Legacy configuration remains accepted but does not authorize any operation.
    tool_allowlist: frozenset[str] = frozenset()
    credential_ref: str | None = None

    @model_validator(mode="after")
    def policy_tools_are_allowlisted(self):
        if not self.read_tool_policies.keys() <= self.read_only_tools:
            raise ValueError("MCP policies require a locally allowlisted tool")
        return self

    @model_validator(mode="after")
    def c03_unsupported_capabilities_fail_closed(self):
        unsupported = {"resources", "prompts", "elicitation", "roots", "sampling"}
        declared = {item.casefold() for item in self.capabilities}
        if declared & unsupported:
            raise ValueError("Unsupported MCP capabilities for the read-only tools MVP")
        return self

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
            **(
                {
                    "read_tool_policies": {
                        name: {
                            **policy.model_dump(mode="json"),
                            "required_scopes": sorted(set(policy.required_scopes)),
                        }
                        for name, policy in server.read_tool_policies.items()
                    }
                }
                if server.read_tool_policies
                else {}
            ),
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
        mcp_credential_cipher()
    except Exception:
        raise RuntimeError(
            "Invalid MCP configuration; check server catalog and credential keys"
        ) from None

    # Strict startup validation: fail fast for invalid enabled servers instead of
    # silently skipping them at runtime. This prevents "baseline resurrection" where
    # an invalid config could be silently re-enabled without a deployment change.
    try:
        for server in servers(for_review=True).values():
            if server.enabled:
                validate_server_configuration(server)
    except Exception:
        raise RuntimeError(
            "Invalid MCP configuration; check server catalog and credential keys"
        ) from None


@lru_cache(maxsize=8)
def _cached_servers(
    enabled_flag: bool,
    payload: str,
    allowed_hosts: tuple[str, ...],
    for_review: bool = False,
) -> tuple[tuple[str, Server], ...]:
    if not enabled_flag:
        return ()
    values = TypeAdapter(list[Server]).validate_json(payload or "[]")
    if len(values) > MAX_SERVERS or len({v.name for v in values}) != len(values):
        raise ValueError("Invalid MCP server catalog")
    if for_review:
        return tuple((value.name, value) for value in values)
    result = {}
    for value in values:
        if not value.enabled:
            continue
        try:
            validate_server_configuration(value, allowed_hosts=set(allowed_hosts))
        except ValueError:
            logger.warning(
                "MCP environment server skipped because its configuration is unavailable"
            )
            continue
        result[value.name] = value
    return tuple(result.items())


def servers(*, for_review: bool = False) -> dict[str, Server]:
    return dict(
        _cached_servers(
            enabled(),
            settings.AI_MCP_SERVERS_JSON or "",
            tuple(settings.AI_MCP_ALLOWED_HOSTS),
            for_review,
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
    return digest(
        {
            "format": FINGERPRINT_FORMAT,
            "name": descriptor["name"],
            "description": descriptor["description"],
            "schema": descriptor["schema"],
            "output_schema": descriptor.get("output_schema"),
            "annotations": descriptor.get("annotations", {}),
            "metadata": descriptor.get("metadata", {}),
        }
    )


def executable_name(server: Server, name: str) -> bool:
    policy = server.read_tool_policies.get(name)
    return (
        name in server.read_only_tools
        and (policy is None or policy.enabled)
        and not any(part in name.lower() for part in BLOCKED_TOOL_NAMES)
    )


def tool_scopes_allowed(server: Server, name: str, scopes: list[str]) -> bool:
    policy = server.read_tool_policies.get(name)
    return policy is None or set(policy.required_scopes).issubset(scopes)


def tool_timeout(server: Server, name: str) -> float:
    policy = server.read_tool_policies.get(name)
    timeout = policy.timeout_seconds if policy else None
    return (
        min(settings.AI_MCP_CALL_TIMEOUT_SECONDS, timeout)
        if timeout
        else settings.AI_MCP_CALL_TIMEOUT_SECONDS
    )


def executable_tool(server: Server, descriptor: dict) -> bool:
    return (
        descriptor.get("fingerprint_format") == FINGERPRINT_FORMAT
        and not descriptor.get("removed", False)
        and executable_name(server, descriptor.get("name", ""))
    )


def tool_revision_hash(descriptor: dict, server_fingerprint: str) -> str:
    return digest(
        {
            "descriptor": descriptor_hash(descriptor),
            "version": descriptor.get("version", 1),
            "server": server_fingerprint,
        }
    )


def revision_catalog(
    catalog: list[dict], previous: list[dict], *, account_changed: bool = False
) -> list[dict]:
    old = {item["name"]: item for item in previous}
    result = []
    for item in catalog:
        prior = old.get(item["name"])
        version = prior.get("version", 1) if prior else 1
        if prior and (
            account_changed
            or prior.get("removed")
            or descriptor_hash(prior) != descriptor_hash(item)
        ):
            # Assign never-reused new revision: raise above the max of
            # (prior version + 1) and any previously issued revision for this name.
            prior_revision = int(prior.get("revision", "1"))
            version = max(version + 1, prior_revision + 1) if prior else version + 1
        result.append({**item, "version": version, "revision": str(version)})
    active = {item["name"] for item in catalog}
    result.extend(
        {
            "name": item["name"],
            "version": item.get("version", 1),
            "revision": str(item.get("revision", 1)),
            "removed": True,
            "fingerprint_format": FINGERPRINT_FORMAT,
        }
        for item in previous
        if item["name"] not in active
    )
    # Enforce tombstone bound: prune oldest tombstones when catalog exceeds
    # MAX_SERVERS, but never remove a tombstone if its name re-appears in the
    # current catalog without a fresh revision. This prevents "baseline
    # resurrection" where a stale tombstone could be dropped and the same
    # descriptor re-registered with an old revision.
    if len(result) > MAX_SERVERS * 2:
        # Keep only the most recent tombstone per name; drop older ones.
        by_name: dict[str, dict] = {}
        for entry in result:
            if entry.get("removed") and entry["name"] not in by_name:
                by_name[entry["name"]] = entry
        # Filter to one tombstone per name, preserving order
        deduped = []
        seen = set()
        for entry in result:
            if entry.get("removed") and entry["name"] in by_name:
                if entry["name"] not in seen:
                    deduped.append(entry)
                    seen.add(entry["name"])
            elif not entry.get("removed"):
                deduped.append(entry)
        result = deduped
    return result


class ManagedServer(Server):
    revision: str = Field(min_length=1, max_length=36)
    authorization_revision: str = Field(default="", max_length=36)
    legacy_empty_epoch: bool = False

    @property
    def endpoint_hash(self) -> str:
        if not self.authorization_revision and not self.legacy_empty_epoch:
            return super().endpoint_hash
        return digest(
            {"configuration": security_fingerprint(self), "revision": self.authorization_revision}
        )
