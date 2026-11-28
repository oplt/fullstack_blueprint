"""Enforce RAG end-to-end evaluation gates from the JSON report.

Structural citation checks always run. Retrieval-quality thresholds are only
enforced for semantic embedding providers: the deterministic ``local`` provider
hashes text into unrelated vectors, so its recall/MRR/NDCG cannot measure
semantic quality and would fail by construction.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
from pathlib import Path

QUALITY_BOUNDS = {
    "recall_at_10": "RAG_RECALL_MIN",
    "mrr": "RAG_MRR_MIN",
    "ndcg_at_10": "RAG_NDCG_MIN",
}
NON_SEMANTIC_PROVIDERS = {"local"}
STRUCTURAL_EXCLUSIONS = {"NOT_RUN", "unstructured"}


def _structural_gate(cases: list[dict]) -> str | None:
    for case in cases:
        if case.get("citation_validation_status") in STRUCTURAL_EXCLUSIONS:
            return f"citation validation not run for {case.get('id')!r}"
        if case.get("citation_structural_validity") != 1:
            return f"invalid citation structure for {case.get('id')!r}"
        if case.get("unsupported_claim_rate") != 0:
            return f"unsupported claims for {case.get('id')!r}"
    return None


def _quality_gate(positive: list[dict]) -> str | None:
    for metric, env_name in QUALITY_BOUNDS.items():
        floor = float(os.environ[env_name])
        if not 0 <= floor <= 1:
            return f"{env_name} must be within [0, 1]"
        if statistics.mean(case[metric] for case in positive) < floor:
            return f"{metric} below {env_name}={floor}"
    return None


def main(report_path: str) -> int:
    report = json.loads(Path(report_path).read_text(encoding="utf-8"))
    cases = report.get("cases") or []
    positive = [case for case in cases if not case.get("no_answer_expected")]
    if not positive or len(cases) != report.get("case_count"):
        print("Missing benchmark cases", file=sys.stderr)
        return 1

    structural_failure = _structural_gate(cases)
    if structural_failure:
        print(f"Structural citation gate failed: {structural_failure}", file=sys.stderr)
        return 1

    if report.get("embedding_provider") in NON_SEMANTIC_PROVIDERS:
        print("RAG retrieval quality gate skipped: deterministic local embeddings are not semantic")
        print("RAG structural citation gate passed")
        return 0

    quality_failure = _quality_gate(positive)
    if quality_failure:
        print(f"Retrieval quality below policy: {quality_failure}", file=sys.stderr)
        return 1

    print("RAG retrieval and structural citation gate passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
