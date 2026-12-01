"""Lightweight, multilingual entity extraction and association.

Memory entities are stored as normalized labels and retrieved by overlap. The
implementation deliberately avoids heavyweight NLP model dependencies: a
curated technology/alias dictionary plus Unicode-aware proper-noun heuristics
provide measurable, deterministic value at near-zero operational cost.

Entities with the same surface name are never merged across scopes here. Scope
and ownership resolution remains the responsibility of the memory service.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

MAX_ENTITIES: Final[int] = 24
MAX_ENTITY_CHARS: Final[int] = 80
MIN_ENTITY_TOKEN_CHARS: Final[int] = 2
MIN_PROPER_NOUN_CHARS: Final[int] = 3

# Canonical technology / product labels. Keys are matched case-insensitively as
# whole tokens; values are the canonical display form.
TECHNOLOGY_ALIASES: Final[dict[str, str]] = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "psql": "PostgreSQL",
    "mysql": "MySQL",
    "sqlite": "SQLite",
    "mongodb": "MongoDB",
    "mongo": "MongoDB",
    "redis": "Redis",
    "qdrant": "Qdrant",
    "pgvector": "pgvector",
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "react": "React",
    "next.js": "Next.js",
    "nextjs": "Next.js",
    "vue": "Vue",
    "svelte": "Svelte",
    "typescript": "TypeScript",
    "javascript": "JavaScript",
    "python": "Python",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "celery": "Celery",
    "alembic": "Alembic",
    "sqlalchemy": "SQLAlchemy",
    "langchain": "LangChain",
    "langgraph": "LangGraph",
    "mem0": "Mem0",
    "ollama": "Ollama",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "shadcn": "shadcn/ui",
    "tailwind": "Tailwind CSS",
    "lucide": "Lucide",
}

# Multi-word canonical entities are matched before single tokens.
_MULTI_WORD_ALIASES: Final[dict[str, str]] = {
    "fullstack blueprint": "Fullstack Blueprint",
    "full stack blueprint": "Fullstack Blueprint",
    "tailwind css": "Tailwind CSS",
    "next js": "Next.js",
    "shadcn ui": "shadcn/ui",
    "vector store": "vector store",
}

_STOPWORDS: Final[frozenset[str]] = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "but",
        "if",
        "then",
        "i",
        "you",
        "we",
        "they",
        "he",
        "she",
        "it",
        "this",
        "that",
        "these",
        "those",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "to",
        "of",
        "in",
        "on",
        "for",
        "with",
        "as",
        "at",
        "by",
        "from",
        "user",
        "assistant",
        "meeting",
        "project",
        "memory",
    }
)

# A capitalized run of up to four words. Uses Unicode word characters so that
# non-Latin scripts (e.g. "Проект", "東京") are preserved instead of dropped.
_CAPITALIZED_RUN = re.compile(
    r"\b[\w][\w.+#@/'-]*(?:\s+[\w][\w.+#@/'-]*){0,3}\b",
    re.UNICODE,
)


@dataclass(frozen=True, slots=True)
class EntityMention:
    label: str
    normalized: str


def normalize_entity(value: str) -> str:
    """Normalize an entity for comparison without destroying its meaning."""

    decomposed = unicodedata.normalize("NFKC", value).strip()
    collapsed = " ".join(decomposed.split())
    return collapsed.casefold()


def canonical_entity(value: str) -> str:
    """Map an alias onto its canonical display label when one is known."""

    normalized = normalize_entity(value)
    if normalized.endswith("s") and normalized[:-1] in TECHNOLOGY_ALIASES:
        normalized = normalized[:-1]
    if normalized in _MULTI_WORD_ALIASES:
        return _MULTI_WORD_ALIASES[normalized]
    return TECHNOLOGY_ALIASES.get(normalized, " ".join(value.split()))


def _is_capitalized(token: str) -> bool:
    stripped = token.lstrip("\"'([")
    if not stripped:
        return False
    first = stripped[0]
    # Scripts without letter case (e.g. CJK) are treated as proper-noun
    # candidates rather than silently discarded.
    return first.isupper() or (not first.islower() and not first.isdigit())


def extract_entities(text: str, *, limit: int = MAX_ENTITIES) -> list[str]:
    """Extract canonical entity labels from arbitrary text.

    Deterministic ordering: known aliases first (they are high confidence),
    then capitalization-based mentions in reading order.
    """

    if not text or not text.strip():
        return []

    lowered = normalize_entity(text)
    found: list[str] = []
    seen: set[str] = set()

    def _add(label: str) -> None:
        normalized = normalize_entity(label)[:MAX_ENTITY_CHARS]
        if not normalized or normalized in seen or normalized in _STOPWORDS:
            return
        if len(normalized) < MIN_ENTITY_TOKEN_CHARS:
            return
        seen.add(normalized)
        found.append(label[:MAX_ENTITY_CHARS])

    for alias, canonical in _MULTI_WORD_ALIASES.items():
        if alias in lowered:
            _add(canonical)
    for alias, canonical in TECHNOLOGY_ALIASES.items():
        if re.search(rf"(?<![\w]){re.escape(alias)}(?![\w])", lowered):
            _add(canonical)
        if len(found) >= limit:
            return found

    # Capitalized runs catch people, organizations, products and projects in
    # Latin and non-Latin scripts. Sentence-start capitalisation is filtered by
    # requiring either a multi-word run or a non-stopword token.
    for match in _CAPITALIZED_RUN.finditer(text):
        candidate = match.group(0).strip(" .,;:!?()[]{}\"'")
        if not candidate or normalize_entity(candidate) in seen:
            continue
        words = candidate.split()
        if len(words) == 1:
            token = words[0]
            if not _is_capitalized(token):
                continue
            if normalize_entity(token) in _STOPWORDS:
                continue
            if not (
                token.isupper()
                or any(ch.isdigit() for ch in token)
                or len(token) >= MIN_PROPER_NOUN_CHARS
            ):
                continue
        elif not _is_capitalized(words[0]):
            continue
        _add(candidate)
        if len(found) >= limit:
            break
    return found


def resolve_entities(values: list[str], *, limit: int = MAX_ENTITIES) -> list[str]:
    """Normalize, canonicalize and de-duplicate an entity list."""

    resolved: list[str] = []
    seen: set[str] = set()
    for value in values:
        label = canonical_entity(value)
        normalized = normalize_entity(label)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        resolved.append(label[:MAX_ENTITY_CHARS])
        if len(resolved) >= limit:
            break
    return resolved


def entity_keys(values: list[str]) -> set[str]:
    return {normalize_entity(canonical_entity(value)) for value in values if value}


def entity_overlap(left: list[str], right: list[str]) -> float:
    """Jaccard overlap of two canonical entity sets in ``[0, 1]``."""

    left_keys = entity_keys(left)
    right_keys = entity_keys(right)
    if not left_keys or not right_keys:
        return 0.0
    return len(left_keys & right_keys) / len(left_keys | right_keys)


def entity_scope_key(*, owner_scope: str, entity: str) -> str:
    """Scope-aware entity key.

    Entities must be resolved inside their authorization scope. This helper
    keeps the scoping explicit for callers that persist entity links without
    accidentally collapsing equal names across tenants.
    """

    return f"{owner_scope}:{normalize_entity(canonical_entity(entity))}"


__all__ = [
    "MAX_ENTITIES",
    "TECHNOLOGY_ALIASES",
    "EntityMention",
    "canonical_entity",
    "entity_keys",
    "entity_overlap",
    "entity_scope_key",
    "extract_entities",
    "normalize_entity",
    "resolve_entities",
]
