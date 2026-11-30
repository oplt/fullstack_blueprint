"""Central confidentiality policy for external data transfer.

Policy is derived from trusted server settings, optional organization policy and
recording restrictions. Client input may only *tighten* the effective policy;
it can never relax a server-side restriction.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from backend.core.config import settings


class ProcessingPolicy(StrEnum):
    LOCAL_ONLY = "local_only"
    HYBRID = "hybrid"
    CLOUD_ALLOWED = "cloud_allowed"


class PolicyViolation(Exception):
    def __init__(self, operation: str, policy: ProcessingPolicy) -> None:
        super().__init__(f"{operation} is not allowed under {policy.value} policy")
        self.operation = operation
        self.policy = policy


_STRICTNESS = {
    ProcessingPolicy.LOCAL_ONLY: 0,
    ProcessingPolicy.HYBRID: 1,
    ProcessingPolicy.CLOUD_ALLOWED: 2,
}
_STT_LOCAL_ENGINES = frozenset({"faster_whisper"})
_LOCAL_AI_PROVIDERS = frozenset({"local", "local_model", "deterministic", "heuristic"})
_MAX_TCP_PORT = 65_535
_current: ContextVar[ProcessingPolicy | None] = ContextVar("processing_policy", default=None)


def parse_policy(value: str | None) -> ProcessingPolicy | None:
    if not value:
        return None
    try:
        return ProcessingPolicy(value.strip().lower())
    except ValueError:
        return None


def strictest(*policies: ProcessingPolicy | None) -> ProcessingPolicy:
    resolved = [policy for policy in policies if policy is not None]
    if not resolved:
        return parse_policy(settings.PROCESSING_POLICY) or ProcessingPolicy.CLOUD_ALLOWED
    return min(resolved, key=lambda policy: _STRICTNESS[policy])


def resolve_policy(
    *,
    organization_policy: str | ProcessingPolicy | None = None,
    requested: str | ProcessingPolicy | None = None,
) -> ProcessingPolicy:
    base = parse_policy(settings.PROCESSING_POLICY) or ProcessingPolicy.CLOUD_ALLOWED
    org = (
        organization_policy
        if isinstance(organization_policy, ProcessingPolicy)
        else parse_policy(organization_policy)
    )
    req = requested if isinstance(requested, ProcessingPolicy) else parse_policy(requested)
    return strictest(base, org, req, _current.get())


def recording_policy(recording: Any | None) -> ProcessingPolicy:
    requested = None
    if recording is not None:
        retention = str(getattr(recording, "retention", "")).lower()
        metadata = getattr(recording, "metadata_json", {}) or {}
        mode = str(metadata.get("processing_mode", "")).lower()
        if retention == "private" or mode in {"confidential", "local", "local_only"}:
            requested = ProcessingPolicy.LOCAL_ONLY
        elif mode == "hybrid":
            requested = ProcessingPolicy.HYBRID
    return resolve_policy(requested=requested)


def current_policy() -> ProcessingPolicy:
    return resolve_policy()


@contextmanager
def use_policy(policy: ProcessingPolicy) -> Iterator[None]:
    token = _current.set(resolve_policy(requested=policy))
    try:
        yield
    finally:
        _current.reset(token)


def _provider_endpoint(provider_key: str) -> str:
    if provider_key in {"openai_compatible", "ollama", "openai-compatible"}:
        return settings.AI_COMPATIBLE_BASE_URL.strip()
    if provider_key == "openai":
        return settings.OPENAI_BASE_URL.strip()
    if provider_key == "anthropic":
        return settings.ANTHROPIC_BASE_URL.strip()
    return ""


def _endpoint_identity(  # noqa: PLR0911 - invalid forms fail closed
    base_url: str,
) -> tuple[str, int, str] | None:
    raw = (base_url or "").strip()
    if not raw:
        return None
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    if port is not None and not 1 <= port <= _MAX_TCP_PORT:
        return None
    host = parsed.hostname.strip().lower().rstrip(".")
    if not host:
        return None
    default_port = 443 if parsed.scheme == "https" else 80
    return host, port or default_port, parsed.scheme


def _trusted_identities() -> set[str]:
    trusted: set[str] = set()
    for item in settings.AI_TRUSTED_INFERENCE_ENDPOINTS.split(","):
        token = item.strip().lower().rstrip("/")
        if not token:
            continue
        parsed = _endpoint_identity(token if "://" in token else f"http://{token}")
        if parsed is not None:
            host, port, _ = parsed
            trusted.add(f"{host}:{port}")
            trusted.add(host)
        else:
            trusted.add(token)
    return trusted


def _hostname_is_local(hostname: str, port: int | None = None) -> bool:
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return False
    identity = f"{host}:{port}" if port is not None else host
    trusted = _trusted_identities()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Non-literal hostnames (for example container aliases) require an
        # operator-provided explicit trust entry.
        return host in trusted or identity in trusted
    if address.is_unspecified or address.is_link_local:
        # Reject 0.0.0.0, ::, 169.254.0.0/16 and cloud metadata endpoints.
        return False
    if address.is_loopback:
        return True
    if address.is_private:
        return host in trusted or identity in trusted
    return False


def endpoint_is_local(base_url: str | None) -> bool:
    """Return True only for trusted server-configured local inference endpoints.

    local_only therefore guarantees data is not sent over an untrusted
    transport. It does not guarantee that the trusted inference server itself
    will not forward prompts to another service.
    """
    identity = _endpoint_identity(base_url or "")
    if identity is None:
        return False
    host, port, _scheme = identity
    return _hostname_is_local(host, port)


def provider_is_remote(
    provider_key: str | None,
    *,
    base_url: str | None = None,
) -> bool:
    key = (provider_key or "").strip().lower()
    if key in _LOCAL_AI_PROVIDERS:
        return False
    endpoint = base_url if base_url is not None else _provider_endpoint(key)
    return not endpoint_is_local(endpoint)


def stt_engine_is_remote() -> bool:
    return settings.stt_engine not in _STT_LOCAL_ENGINES


def allows_cloud_audio(policy: ProcessingPolicy) -> bool:
    return policy is ProcessingPolicy.CLOUD_ALLOWED


def allows_cloud_text(policy: ProcessingPolicy) -> bool:
    return policy in {ProcessingPolicy.HYBRID, ProcessingPolicy.CLOUD_ALLOWED}


def allows_cloud_embeddings(policy: ProcessingPolicy) -> bool:
    return policy is ProcessingPolicy.CLOUD_ALLOWED


def allows_external_tools(policy: ProcessingPolicy, *, read_only: bool = False) -> bool:
    if policy is ProcessingPolicy.CLOUD_ALLOWED:
        return True
    if policy is ProcessingPolicy.HYBRID:
        return read_only or settings.PROCESSING_HYBRID_EXTERNAL_TOOLS
    return False


def ensure_audio_allowed(policy: ProcessingPolicy, *, remote: bool | None = None) -> None:
    remote = stt_engine_is_remote() if remote is None else remote
    effective = resolve_policy(requested=policy)
    if remote and not allows_cloud_audio(effective):
        raise PolicyViolation("remote audio transcription", effective)


def ensure_text_allowed(
    policy: ProcessingPolicy,
    *,
    provider_key: str | None,
    base_url: str | None = None,
) -> None:
    effective = resolve_policy(requested=policy)
    if provider_is_remote(provider_key, base_url=base_url) and not allows_cloud_text(effective):
        raise PolicyViolation("remote text generation", effective)


def ensure_embeddings_allowed(
    policy: ProcessingPolicy,
    *,
    provider_key: str | None,
    base_url: str | None = None,
) -> None:
    effective = resolve_policy(requested=policy)
    if provider_is_remote(provider_key, base_url=base_url) and not allows_cloud_embeddings(
        effective
    ):
        raise PolicyViolation("remote embedding generation", effective)


def ensure_external_tool_allowed(
    policy: ProcessingPolicy, operation: str, *, read_only: bool = False
) -> None:
    effective = resolve_policy(requested=policy)
    if not allows_external_tools(effective, read_only=read_only):
        raise PolicyViolation(f"external tool {operation}", effective)
