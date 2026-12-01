"""Unit tests for entity extraction and association."""

from __future__ import annotations

from backend.modules.memory.entities import (
    canonical_entity,
    entity_overlap,
    entity_scope_key,
    extract_entities,
    normalize_entity,
    resolve_entities,
)


def test_extracts_known_technologies_and_canonicalizes_aliases() -> None:
    entities = extract_entities("I use FastAPI with postgres and Mem0.")

    assert "FastAPI" in entities
    assert "PostgreSQL" in entities
    assert "Mem0" in entities


def test_normalizes_unicode_without_destroying_it() -> None:
    assert normalize_entity("  ＦastAPI  ") == "fastapi"  # noqa: RUF001
    assert canonical_entity("postgres") == "PostgreSQL"
    assert canonical_entity("FastAPI") == "FastAPI"


def test_extracts_non_latin_proper_nouns() -> None:
    entities = extract_entities("Мария работает над проектом. 東京 is the location.")

    assert any("Мария" in entity for entity in entities)
    assert any("東京" in entity for entity in entities)


def test_resolve_entities_deduplicates_by_alias() -> None:
    resolved = resolve_entities(["postgres", "PostgreSQL", "fastapi", "FastAPI"])

    assert resolved == ["PostgreSQL", "FastAPI"]


def test_entity_overlap_is_jaccard() -> None:
    assert entity_overlap(["FastAPI", "PostgreSQL"], ["fastapi"]) == 0.5
    assert entity_overlap([], ["FastAPI"]) == 0.0


def test_entity_scope_prevents_cross_tenant_collapse() -> None:
    left = entity_scope_key(owner_scope="tenant-a", entity="PostgreSQL")
    right = entity_scope_key(owner_scope="tenant-b", entity="PostgreSQL")

    assert left != right
    assert left.endswith(":postgresql")
