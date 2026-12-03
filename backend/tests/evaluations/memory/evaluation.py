"""Deterministic memory ranking evaluation over labeled multilingual fixtures."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from backend.modules.memory.domain import MemoryItem, MemoryLevel, MemoryMetadata, MemoryType
from backend.modules.memory.ranking import MemoryRanker
from backend.tests.evaluations.rag.metrics import ndcg_at_k, recall_at_k, reciprocal_rank

CASES = Path(__file__).with_name("cases.json")


@dataclass(frozen=True, slots=True)
class MemoryRetrievalReport:
    cases: int
    recall_at_5: float
    recall_at_10: float
    mrr: float
    ndcg_at_10: float


def evaluate_retrieval() -> MemoryRetrievalReport:
    """Measure ranking only; source authorization and model accuracy need separate tests."""
    fixture = json.loads(CASES.read_text())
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
    )
