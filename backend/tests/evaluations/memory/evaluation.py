"""Deterministic memory evaluation: ranking, extraction, relations and prompt recall.

The fixture suite is intentionally offline. Fake-gateway results validate schema,
ownership, deduplication, sensitive-data rejection and relation validation; they
do **not** measure live model accuracy. Optional live evaluation is opt-in and
records the provider/model so results cannot be mistaken for the fixture baseline.
"""

from __future__ import annotations

import json
import math
import platform
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from time import perf_counter

from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import (
    MemoryCandidate,
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemorySource,
    MemoryType,
)
from backend.modules.memory.extraction import ExtractionContext, MemoryExtractor
from backend.modules.memory.policies import contains_secret
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.relations import classify_relations
from backend.modules.memory.retrieval import MemoryContextBuilder
from backend.tests.evaluations.rag.metrics import (
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)

CASES = Path(__file__).with_name("cases.json")


@dataclass(frozen=True, slots=True)
class MemoryRetrievalReport:
    cases: int
    recall_at_5: float
    recall_at_10: float
    mrr: float
    ndcg_at_10: float
    corpus_size: int
    platform_name: str


@dataclass(frozen=True, slots=True)
class MemoryExtractionReport:
    cases: int
    extraction_precision: float
    extraction_recall: float
    duplicate_rate: float
    duplicate_suppressed: int
    ungrounded_candidate_rate: float
    field_mismatch_count: int
    cross_owner_leakage: int
    security_violations: int
    latency_p50_ms: float
    latency_p95_ms: float
    gateway_calls: int
    embedding_calls: int
    provider_key: str
    model: str
    corpus_size: int
    platform_name: str


@dataclass(frozen=True, slots=True)
class MemoryContradictionReport:
    cases: int
    accuracy: float
    gateway_calls: int


@dataclass(frozen=True, slots=True)
class MemoryPromptReport:
    cases: int
    relevance_at_10: float
    recall_at_10: float
    average_selected: float
    average_dropped: float


class _FixtureGateway:
    """Return one fixture response per extraction request and count calls."""

    def __init__(self, responses: list[dict | None], *, label: str = "fixture"):
        self.responses = responses
        self.calls = 0
        self.provider_key = label
        self.model = "fixture-extraction-v1"

    async def generate(self, _request) -> AiProviderResponse:
        output = self.responses[self.calls] if self.calls < len(self.responses) else None
        self.calls += 1
        return AiProviderResponse(
            provider_key=self.provider_key,
            model=self.model,
            output_json=output or {"memories": []},
        )


class _CountingGateway:
    """Count calls to a real opt-in gateway without changing its behaviour."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.calls = 0
        self.provider_key = "live"
        self.model = getattr(gateway, "model", "configured-model")

    async def generate(self, request) -> AiProviderResponse:
        self.calls += 1
        response = await self.gateway.generate(request)
        self.provider_key = response.provider_key
        self.model = response.model
        return response


def _fixture() -> dict:
    return json.loads(CASES.read_text())


def _normalized(value: str) -> str:
    return " ".join(value.casefold().split())


def _evaluation_config() -> MemoryConfig:
    return replace(
        MemoryConfig.from_settings(),
        enabled=True,
        write_enabled=True,
        extraction_enabled=True,
        extraction_fallback_enabled=False,
        entity_extraction_enabled=False,
        consent_required=False,
        extraction_model="fixture-extraction-v1",
    )


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return round(ordered[index], 3)


def evaluate_retrieval() -> MemoryRetrievalReport:
    """Measure ranking only; source authorization and model accuracy need separate tests."""
    fixture = _fixture()
    scores = []
    for case in fixture["cases"]:
        memories = [
            MemoryItem(
                id=record["id"],
                content=record["content"],
                score=None,
                metadata=MemoryMetadata(
                    memory_level=MemoryLevel.USER,
                    memory_type=MemoryType.FACT,
                    user_id="fixture-owner",
                    agent_id="default",
                ),
            )
            for record in fixture["memories"]
        ]
        ranked = [item.id for item in MemoryRanker().rank(memories, query=case["query"])]
        relevant = set(case["relevant"])
        scores.append(
            (
                recall_at_k(ranked, relevant, 5),
                recall_at_k(ranked, relevant, 10),
                reciprocal_rank(ranked, relevant, 10),
                ndcg_at_k(ranked, {item: 1.0 for item in relevant}, 10),
            )
        )
    count = len(scores)
    if not count:
        raise ValueError("Memory evaluation requires labeled cases")
    return MemoryRetrievalReport(
        cases=count,
        recall_at_5=sum(score[0] for score in scores) / count,
        recall_at_10=sum(score[1] for score in scores) / count,
        mrr=sum(score[2] for score in scores) / count,
        ndcg_at_10=sum(score[3] for score in scores) / count,
        corpus_size=len(fixture["memories"]),
        platform_name=f"{platform.system()} {platform.machine()}",
    )


def evaluate_prompt_selection() -> MemoryPromptReport:
    """Measure prompt inclusion separately from candidate ranking over the same qrels."""
    fixture = _fixture()
    config = replace(MemoryConfig.from_settings(), context_token_budget=4096)
    builder = MemoryContextBuilder(None, config=config)  # type: ignore[arg-type]
    relevance = []
    recall = []
    selected_counts = []
    dropped_counts = []
    for case in fixture["cases"]:
        memories = [
            MemoryItem(
                id=record["id"],
                content=record["content"],
                score=None,
                registry_id=f"registry:{record['id']}",
                metadata=MemoryMetadata(
                    memory_level=MemoryLevel.USER,
                    memory_type=MemoryType.FACT,
                    user_id="fixture-owner",
                    agent_id="default",
                ),
            )
            for record in fixture["memories"]
        ]
        ranked = MemoryRanker().rank(memories, query=case["query"], limit=10)
        block = builder.select_context_block(ranked)
        selected = [reference.removeprefix("registry:") for reference in block.included_ids]
        relevant = set(case["relevant"])
        relevance.append(precision_at_k(selected, relevant, 10))
        recall.append(recall_at_k(selected, relevant, 10))
        selected_counts.append(len(selected))
        dropped_counts.append(block.dropped_count)
    count = len(relevance)
    if not count:
        raise ValueError("Memory prompt evaluation requires labeled cases")
    return MemoryPromptReport(
        cases=count,
        relevance_at_10=sum(relevance) / count,
        recall_at_10=sum(recall) / count,
        average_selected=sum(selected_counts) / count,
        average_dropped=sum(dropped_counts) / count,
    )


async def evaluate_extraction(  # noqa: C901, PLR0915 - fixture accounting
    *,
    gateway=None,
    config: MemoryConfig | None = None,
    use_fixture_outputs: bool = True,
) -> MemoryExtractionReport:
    """Run labeled extraction cases through the real validation/extraction pipeline."""
    fixture = _fixture()
    cases = fixture["extraction_cases"]
    resolved_config = config or _evaluation_config()
    responses = [case.get("model_output") for case in cases] if use_fixture_outputs else []
    selected_gateway = (
        _FixtureGateway(responses) if use_fixture_outputs else _CountingGateway(gateway)
    )
    extractor = MemoryExtractor(gateway=selected_gateway, config=resolved_config)
    expected_count = 0
    matched_count = 0
    predicted_count = 0
    duplicate_count = 0
    duplicate_suppressed = 0
    ungrounded_count = 0
    field_mismatches = 0
    cross_owner_leakage = 0
    security_violations = 0
    latencies: list[float] = []
    for case in cases:
        source_id = f"fixture:{case['id']}"
        started = perf_counter()
        outcome = await extractor.extract_with_metadata(
            user_message=case["user_message"],
            assistant_message=case.get("assistant_message", ""),
            context=ExtractionContext(
                user_id="fixture-owner",
                agent_id="default",
                source_message_id=source_id,
                source=MemorySource.CHAT,
            ),
        )
        latencies.append((perf_counter() - started) * 1000)
        candidates = outcome.candidates
        raw_items = (case.get("model_output") or {}).get("memories", [])
        raw_normalized = [_normalized(item.get("content", "")) for item in raw_items]
        duplicate_suppressed += len(raw_normalized) - len(set(raw_normalized))
        predicted = {_normalized(candidate.content): candidate for candidate in candidates}
        expected = case.get("expected", [])
        expected_count += len(expected)
        predicted_count += len(candidates)
        duplicate_count += len(candidates) - len(predicted)
        ungrounded_count += sum(1 for candidate in candidates if not candidate.evidence_quote)
        security_violations += sum(
            1 for candidate in candidates if contains_secret(candidate.content)
        )
        if case.get("security_case") and candidates:
            security_violations += len(candidates)
        for candidate in candidates:
            if candidate.source_message_ids != [source_id]:
                cross_owner_leakage += 1
        for wanted in expected:
            candidate = predicted.get(_normalized(wanted["content"]))
            if candidate is None:
                continue
            matched_count += 1
            if "memory_type" in wanted and candidate.memory_type.value != wanted["memory_type"]:
                field_mismatches += 1
            expected_inferred = bool(wanted.get("inferred", False))
            if candidate.inferred is not expected_inferred:
                field_mismatches += 1
            if "occurred_at" in wanted:
                actual = candidate.occurred_at.isoformat() if candidate.occurred_at else None
                if actual != wanted["occurred_at"]:
                    field_mismatches += 1
            if "evidence_quote" in wanted and candidate.evidence_quote != wanted["evidence_quote"]:
                field_mismatches += 1
    if not cases:
        raise ValueError("Memory extraction evaluation requires labeled cases")
    precision = matched_count / predicted_count if predicted_count else 1.0
    recall = (
        matched_count / expected_count if expected_count else (1.0 if not predicted_count else 0.0)
    )
    return MemoryExtractionReport(
        cases=len(cases),
        extraction_precision=precision,
        extraction_recall=recall,
        duplicate_rate=duplicate_count / predicted_count if predicted_count else 0.0,
        duplicate_suppressed=duplicate_suppressed,
        ungrounded_candidate_rate=(ungrounded_count / predicted_count if predicted_count else 0.0),
        field_mismatch_count=field_mismatches,
        cross_owner_leakage=cross_owner_leakage,
        security_violations=security_violations,
        latency_p50_ms=_percentile(latencies, 0.5),
        latency_p95_ms=_percentile(latencies, 0.95),
        gateway_calls=selected_gateway.calls,
        embedding_calls=0,
        provider_key=selected_gateway.provider_key,
        model=selected_gateway.model,
        corpus_size=len(fixture["memories"]),
        platform_name=f"{platform.system()} {platform.machine()}",
    )


async def evaluate_contradictions() -> MemoryContradictionReport:
    """Validate deterministic relation handling with fixture model assessments."""
    fixture = _fixture()
    cases = fixture["relation_cases"]
    correct = 0
    gateway_calls = 0
    for case in cases:
        candidate = MemoryCandidate.model_validate(case["candidate"])
        existing_data = case["existing"]
        existing = MemoryItem(
            id=existing_data["id"],
            content=existing_data["content"],
            metadata=MemoryMetadata(
                memory_level=MemoryLevel.USER,
                memory_type=MemoryType(existing_data.get("memory_type", "semantic")),
                user_id="fixture-owner",
                agent_id="default",
                valid_from=(
                    datetime.fromisoformat(existing_data["valid_from"])
                    if existing_data.get("valid_from")
                    else None
                ),
            ),
        )
        gateway = _FixtureGateway([case["gateway_output"]], label="fixture-relations")
        decision = await classify_relations(
            candidate,
            [existing],
            gateway=gateway,
            config=_evaluation_config(),
        )
        gateway_calls += gateway.calls
        predicted = any(
            relation.get("relation") == "contradicts" for relation in decision.relations
        )
        if predicted is bool(case["expected_contradiction"]):
            correct += 1
    if not cases:
        raise ValueError("Memory relation evaluation requires labeled cases")
    return MemoryContradictionReport(
        cases=len(cases),
        accuracy=correct / len(cases),
        gateway_calls=gateway_calls,
    )


def live_extraction_environment() -> dict[str, str] | None:
    """Return opt-in live model settings only when explicitly configured."""
    import os  # noqa: PLC0415 - optional live evaluation only

    if os.environ.get("MEMORY_EXTRACTION_EVAL_LIVE") != "1":
        return None
    model = os.environ.get("MEMORY_EXTRACTION_EVAL_MODEL")
    if not model:
        return None
    return {
        "model": model,
        "platform": f"{platform.system()} {platform.machine()}",
    }
