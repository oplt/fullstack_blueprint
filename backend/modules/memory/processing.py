"""Deterministic memory routing and rule-based fallback extraction.

Semantic extraction lives in :mod:`backend.modules.memory.extraction`. This
module retains only logic that is safe and meaningful without a language model:

- routing an already-extracted candidate to a memory layer,
- input normalization and security-oriented filtering,
- a conservative rule-based candidate extractor used only as an explicit
  fallback when no extraction model is available.

It deliberately avoids hardcoded semantic confidence values and English-only
contradiction detection, which now live behind validated model output and the
consolidation rules respectively.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.modules.memory.domain import (
    MemoryLevel,
    MemorySource,
    MemoryType,
    default_level_for_type,
)

TASK_STATE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(current(ly)?|working on|in progress|next step|todo|task)\b"),
    re.compile(r"(?i)\b(plan|step \d+|unfinished|pending)\b"),
)

PROJECT_DECISION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(chosen|selected|using|decided|architecture|stack)\b"),
    re.compile(r"(?i)\b(postgres|postgresql|mysql|mongodb|redis|fastapi|django)\b"),
)

PREFERENCE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(prefer|likes?|wants?|always use|please use)\b"),
    re.compile(r"(?i)\b(beginner.friendly|detailed|concise|examples?)\b"),
)

EVENT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(completed|finished|started|changed|corrected|onboarding)\b"),
)

AGENT_RULE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(always|never|must|should always|tool preference)\b"),
)


@dataclass(slots=True)
class RoutedMemory:
    content: str
    memory_level: MemoryLevel
    memory_type: MemoryType
    confidence: float
    source: MemorySource = MemorySource.CHAT


class MemoryRouter:
    """Route an application-owned memory category to the correct layer.

    The router never accepts a model-supplied level. It maps the validated
    memory type through the single authoritative ``default_level_for_type``
    table and only falls back to keyword heuristics for the deterministic
    rule extractor, which has no semantic type from a model.
    """

    def route(
        self,
        *,
        content: str,
        explicit_level: MemoryLevel | None = None,
        explicit_type: MemoryType | None = None,
        is_task_state: bool = False,
        is_project_decision: bool = False,
        is_agent_rule: bool = False,
        is_event: bool = False,
    ) -> RoutedMemory:
        if explicit_type is not None:
            return RoutedMemory(
                content=content,
                memory_level=explicit_level or default_level_for_type(explicit_type),
                memory_type=explicit_type,
                confidence=0.9,
            )
        if explicit_level is not None:
            return RoutedMemory(
                content=content,
                memory_level=explicit_level,
                memory_type=MemoryType.SEMANTIC,
                confidence=0.85,
            )

        if is_task_state or any(p.search(content) for p in TASK_STATE_PATTERNS):
            return RoutedMemory(
                content=content,
                memory_level=MemoryLevel.SESSION,
                memory_type=MemoryType.TASK_STATE,
                confidence=0.7,
            )

        if is_project_decision or any(p.search(content) for p in PROJECT_DECISION_PATTERNS):
            return RoutedMemory(
                content=content,
                memory_level=MemoryLevel.PROJECT,
                memory_type=MemoryType.DECISION,
                confidence=0.82,
            )

        if is_agent_rule or any(p.search(content) for p in AGENT_RULE_PATTERNS):
            return RoutedMemory(
                content=content,
                memory_level=MemoryLevel.AGENT,
                memory_type=MemoryType.INSTRUCTION,
                confidence=0.78,
            )

        if is_event or any(p.search(content) for p in EVENT_PATTERNS):
            return RoutedMemory(
                content=content,
                memory_level=MemoryLevel.EPISODIC,
                memory_type=MemoryType.EVENT,
                confidence=0.75,
            )

        if any(p.search(content) for p in PREFERENCE_PATTERNS):
            return RoutedMemory(
                content=content,
                memory_level=MemoryLevel.USER,
                memory_type=MemoryType.PREFERENCE,
                confidence=0.85,
            )

        return RoutedMemory(
            content=content,
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.SEMANTIC,
            confidence=0.72,
        )


EXTRACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(user prefers? .{5,120}|prefers? (beginner|detailed|concise).{0,80})"),
    re.compile(r"(?i)(building|working on|creating) (a |an )?.{5,80}"),
    re.compile(r"(?i)(wants?|needs?) .{0,40}(examples?|fastapi|postgres|react)"),
    re.compile(r"(?i)(for project .{3,60},? (the )?(chosen|using|db is) .{3,80})"),
    re.compile(r"(?i)(current plan|next step|working on task)[:.]? .{5,120}"),
)
MIN_DURABLE_MEMORY_SENTENCE_CHARS = 12


@dataclass(slots=True)
class ExtractionCandidate:
    content: str
    routed: RoutedMemory
    source_message_id: str | None = None


class RuleBasedMemoryExtractor:
    """Conservative deterministic fallback extractor.

    This is not semantic extraction. It is used only when the configured model
    cannot extract, and its candidates are written with reduced confidence.
    """

    def __init__(self, router: MemoryRouter | None = None):
        self.router = router or MemoryRouter()

    def extract_from_turn(
        self,
        *,
        user_message: str,
        assistant_message: str,
        source_message_id: str | None = None,
    ) -> list[ExtractionCandidate]:
        from backend.modules.memory.policies import (  # noqa: PLC0415 - avoids import cycle
            contains_secret,
            is_ephemeral_statement,
        )

        candidates: list[ExtractionCandidate] = []
        for text in (user_message, assistant_message):
            for match in self._iter_sentences(text):
                normalized = match.strip()
                if len(normalized) < MIN_DURABLE_MEMORY_SENTENCE_CHARS:
                    continue
                if contains_secret(normalized):
                    continue
                if is_ephemeral_statement(normalized):
                    continue
                if not self._looks_durable(normalized):
                    continue
                routed = self.router.route(content=normalized)
                candidates.append(
                    ExtractionCandidate(
                        content=normalized,
                        routed=routed,
                        source_message_id=source_message_id,
                    )
                )
        return self._dedupe_candidates(candidates)

    def _iter_sentences(self, text: str) -> list[str]:
        parts = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
        extracted: list[str] = []
        for raw_part in parts:
            part = raw_part.strip()
            if part:
                extracted.append(part)
            for pattern in EXTRACT_PATTERNS:
                for match in pattern.findall(part):
                    if isinstance(match, tuple):
                        extracted.append(" ".join(m for m in match if m))
                    else:
                        extracted.append(str(match))
        return extracted

    def _looks_durable(self, text: str) -> bool:
        if any(pattern.search(text) for pattern in EXTRACT_PATTERNS):
            return True
        durable_markers = (
            "prefer",
            "building",
            "project",
            "chosen",
            "using",
            "goal",
            "always",
            "instruction",
            "postgres",
            "fastapi",
        )
        lowered = text.lower()
        return any(marker in lowered for marker in durable_markers)

    def _dedupe_candidates(
        self, candidates: list[ExtractionCandidate]
    ) -> list[ExtractionCandidate]:
        seen: set[str] = set()
        unique: list[ExtractionCandidate] = []
        for candidate in candidates:
            key = " ".join(candidate.content.split()).casefold()
            if key in seen:
                continue
            seen.add(key)
            unique.append(candidate)
        return unique


# Backward-compatible alias for any consumer that imported the old name.
MemoryExtractor = RuleBasedMemoryExtractor


__all__ = [
    "ExtractionCandidate",
    "MemoryExtractor",
    "MemoryRouter",
    "RoutedMemory",
    "RuleBasedMemoryExtractor",
]
