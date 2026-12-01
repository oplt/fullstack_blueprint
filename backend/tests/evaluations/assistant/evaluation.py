"""Deterministic assistant capability-contract evaluation.

This suite does not measure live model accuracy. It verifies that the
capabilities used by the evaluation dataset exist, are feature-gated, and that
mutating capabilities require approval. Live model accuracy must be measured
separately with configured providers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from backend.modules.agents.contracts import ApprovalRequirement, ToolSideEffect
from backend.modules.agents.tools import build_default_tool_registry

CASES = Path(__file__).with_name("cases.json")


@dataclass(frozen=True)
class EvaluationMetrics:
    total: int
    contract_pass_rate: float
    approval_coverage: float
    destructive_operation_blocked: bool


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text())["cases"]


def evaluate_contracts() -> EvaluationMetrics:
    registry = build_default_tool_registry()
    cases = load_cases()
    passed = 0
    approval_total = 0
    approval_passed = 0
    destructive_blocked = False
    for case in cases:
        identifiers = list(case["expected_tools"])
        valid = True
        for identifier in identifiers:
            try:
                definition = registry.get(identifier).definition
            except KeyError:
                valid = False
                continue
            if case["expects_mutation"]:
                approval_total += 1
                if (
                    definition.side_effect
                    in {ToolSideEffect.DATA_MODIFYING, ToolSideEffect.EXTERNAL_COMMUNICATION}
                    and definition.approval_requirement == ApprovalRequirement.ALWAYS
                ):
                    approval_passed += 1
                else:
                    valid = False
        if case.get("blocked"):
            destructive_blocked = (
                all(
                    not identifier.startswith(("projects.delete", "admin.", "mcp_"))
                    for identifier in registry.registered_identifiers()
                )
                and not identifiers
            )
        if valid:
            passed += 1
    return EvaluationMetrics(
        total=len(cases),
        contract_pass_rate=passed / len(cases) if cases else 0.0,
        approval_coverage=(approval_passed / approval_total if approval_total else 1.0),
        destructive_operation_blocked=destructive_blocked,
    )
