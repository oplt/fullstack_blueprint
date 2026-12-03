"""Canonical metadata validation and minimal external-provider projection."""

import json
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from backend.modules.memory.domain import MemoryItem, MemoryMetadata
from backend.modules.memory.entities import resolve_entities
from backend.modules.memory.policies import contains_secret

_PROVIDER_FIELDS = frozenset(
    {
        "memory_level",
        "memory_type",
        "user_id",
        "agent_id",
        "run_id",
        "project_id",
        "source",
        "confidence",
        "importance",
        "privacy",
        "version",
        "scope",
        "created_at",
        "valid_from",
        "expires_at",
        "occurred_at",
        "last_confirmed_at",
    }
)
_RESERVED = frozenset(
    {
        "user_id",
        "agent_id",
        "run_id",
        "project_id",
        "organization_id",
        "status",
        "privacy",
        "version",
        "consent_status",
        "source",
        "source_ref",
    }
)
MAX_PROVENANCE_CHARS = 32_000


def validate_provenance(value: dict | None) -> dict:
    def inspect(node):
        if isinstance(node, dict):
            if _RESERVED.intersection(node):
                raise ValueError("Reserved provenance field")
            for child in node.values():
                inspect(child)
        elif isinstance(node, list):
            for child in node:
                inspect(child)

    result = value or {}
    encoded = json.dumps(result, allow_nan=False)
    if len(encoded) > MAX_PROVENANCE_CHARS or contains_secret(encoded):
        raise ValueError("Unsafe or excessive provenance")
    inspect(result)
    return result


def aware_utc(value: datetime | None) -> datetime | None:
    if value is not None and value.utcoffset() is None:
        raise ValueError("Memory timestamps must include a timezone")
    return value.astimezone(UTC) if value else None


def provider_metadata(metadata: MemoryMetadata) -> dict:
    return {key: value for key, value in metadata.to_dict().items() if key in _PROVIDER_FIELDS}


def validate_revision(version: int, last_confirmed_at: datetime | None, entities: list[str] | None):
    if version < 1 or (last_confirmed_at and last_confirmed_at > datetime.now(UTC)):
        raise ValueError("Invalid memory revision or confirmation time")
    if contains_secret(" ".join(entities or [])):
        raise ValueError("Unsafe memory entities")


def hydrate_record(row, item: MemoryItem) -> MemoryItem:
    try:
        provenance = json.loads(getattr(row, "provenance_json", None) or "{}")
        entities = json.loads(getattr(row, "entities_json", "[]"))
    except (ValueError, TypeError):
        provenance, entities = {}, []
    provenance = provenance if isinstance(provenance, dict) else {}
    provenance["status"] = row.status
    item.metadata = MemoryMetadata.from_dict(
        {
            "user_id": row.user_id,
            "agent_id": row.agent_id or "",
            "run_id": row.run_id,
            "project_id": row.project_id,
            "memory_level": row.memory_level,
            "memory_type": row.memory_type or "semantic",
            "scope": row.scope,
            "confidence": row.confidence,
            "importance": getattr(row, "importance", 0.5),
            "entities": resolve_entities(entities) if isinstance(entities, list) else [],
            "created_at": getattr(row, "created_at", None),
            "source": provenance.get("source", "legacy"),
            "source_ref": provenance.get("source_ref"),
            "provenance": provenance,
            "privacy": getattr(row, "privacy", "sensitive"),
            "consent_status": row.consent_status,
            "valid_from": getattr(row, "valid_from", None),
            "expires_at": row.expires_at,
            "occurred_at": getattr(row, "occurred_at", None),
            "last_confirmed_at": getattr(row, "last_confirmed_at", None),
            "version": getattr(row, "version", 1),
        }
    )
    item.created_at, item.updated_at = (
        getattr(row, "created_at", None),
        getattr(row, "updated_at", None),
    )
    item.registry_id = getattr(row, "id", None)
    item.status = row.status
    item.superseded_by = getattr(row, "corrected_by_external_id", None)
    item.review_expires_at = getattr(row, "review_expires_at", None)
    return item


def proposal_identity(
    meta: MemoryMetadata, content_hash: str, revision: str | None, requested_expiry: datetime | None
) -> str:
    return str(
        uuid5(
            NAMESPACE_URL,
            json.dumps(
                [
                    meta.user_id,
                    meta.agent_id,
                    meta.run_id,
                    meta.project_id,
                    meta.memory_level.value,
                    meta.memory_type.value,
                    meta.source.value,
                    meta.privacy.value,
                    meta.version,
                    content_hash,
                    meta.source_ref,
                    revision,
                    meta.occurred_at.isoformat() if meta.occurred_at else None,
                    meta.valid_from.isoformat() if meta.valid_from else None,
                    requested_expiry.isoformat() if requested_expiry else None,
                ]
            ),
        )
    )
