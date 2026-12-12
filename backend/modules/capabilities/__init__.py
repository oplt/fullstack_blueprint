"""Capability metadata and availability evaluation."""

from backend.modules.capabilities.registry import (
    CAPABILITY_REGISTRY,
    CapabilityDefinition,
    CapabilityManifest,
    CapabilityRegistry,
    require_capability_enabled,
)

__all__ = [
    "CAPABILITY_REGISTRY",
    "CapabilityDefinition",
    "CapabilityManifest",
    "CapabilityRegistry",
    "require_capability_enabled",
]
