"""Chronological reconciliation keeps status, evidence and ordering."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.meetings.analysis_contracts import (
    CommitmentCandidate,
    DecisionCandidate,
    EvidenceRef,
    MeetingAnalysis,
)
from backend.modules.meetings.reconciliation import reconcile_analysis, reconcile_with_model


def ref(segment_id: str) -> EvidenceRef:
    return EvidenceRef(segment_id=segment_id)


def test_duplicate_decisions_keep_latest_status_and_merged_evidence():
    analysis = MeetingAnalysis(
        summary="summary",
        decisions=[
            DecisionCandidate(
                title="Use Firebase",
                status="proposed",
                evidence=[ref("seg-1")],
            ),
            DecisionCandidate(
                title="Use Firebase",
                status="superseded",
                evidence=[ref("seg-2")],
            ),
            DecisionCandidate(
                title="Use Keycloak",
                status="confirmed",
                evidence=[ref("seg-3")],
            ),
        ],
        commitments=[
            CommitmentCandidate(
                title="Prepare integration",
                status="accepted",
                evidence=[ref("seg-4")],
            ),
            CommitmentCandidate(
                title="Prepare integration",
                status="accepted",
                evidence=[ref("seg-4")],
            ),
        ],
    )
    positions = {f"seg-{index}": index for index in range(1, 6)}
    reconciled = reconcile_analysis(analysis, positions)

    assert [decision.title for decision in reconciled.decisions] == [
        "Use Firebase",
        "Use Keycloak",
    ]
    firebase = reconciled.decisions[0]
    assert firebase.status == "superseded"
    assert [item.segment_id for item in firebase.evidence] == ["seg-1", "seg-2"]
    assert firebase.candidate_id
    assert len(reconciled.commitments) == 1
    assert [item.segment_id for item in reconciled.commitments[0].evidence] == ["seg-4"]


def test_reconciliation_orders_by_earliest_evidence():
    analysis = MeetingAnalysis(
        summary="",
        decisions=[
            DecisionCandidate(title="Later", evidence=[ref("seg-5")]),
            DecisionCandidate(title="Earlier", evidence=[ref("seg-1")]),
        ],
    )
    reconciled = reconcile_analysis(analysis, {"seg-1": 0, "seg-5": 4})
    assert [decision.title for decision in reconciled.decisions] == ["Earlier", "Later"]


def test_reconciliation_does_not_invent_evidence():
    analysis = MeetingAnalysis(
        summary="",
        decisions=[DecisionCandidate(title="Only", evidence=[ref("seg-1")])],
    )
    reconciled = reconcile_analysis(analysis, {"seg-1": 0})
    assert [item.segment_id for item in reconciled.decisions[0].evidence] == ["seg-1"]


def test_later_proposal_cannot_confirm_or_revive_a_decision():
    analysis = MeetingAnalysis(
        decisions=[
            DecisionCandidate(title="Use Firebase", status="rejected", evidence=[ref("seg-1")]),
            DecisionCandidate(title="Use Firebase", status="confirmed", evidence=[ref("seg-2")]),
        ]
    )
    result = reconcile_analysis(analysis, {"seg-1": 0, "seg-2": 1})
    assert result.decisions[0].status != "confirmed"


@pytest.mark.asyncio
async def test_nonreducing_reconciliation_terminates_without_omitting_candidates():
    calls = 0

    async def echo(request):
        nonlocal calls
        calls += 1
        if calls > 8:
            raise RuntimeError("Unbounded reconciliation")
        payload = json.loads(request.messages[-1].content)
        return AiProviderResponse(
            provider_key="test", model="test", output_json=payload.get("analysis", payload)
        )

    analysis = MeetingAnalysis(
        decisions=[
            DecisionCandidate(
                title=f"Decision {i}", rationale="x" * 700, evidence=[ref(f"seg-{i}")]
            )
            for i in range(2)
        ]
    )
    with pytest.raises(ValueError):
        await reconcile_with_model(
            gateway=SimpleNamespace(generate=echo),
            model="test",
            provider_key="test",
            analysis=analysis,
            positions={"seg-0": 0, "seg-1": 1},
            count_tokens=len,
            max_tokens=1200,
            max_output_tokens=100,
        )
    assert calls <= 8


def test_commitment_linked_to_superseded_decision_is_not_action_eligible():
    analysis = MeetingAnalysis(
        decisions=[
            DecisionCandidate(
                candidate_id="firebase",
                title="Use Firebase",
                status="superseded",
                evidence=[ref("seg-1")],
            )
        ],
        commitments=[
            CommitmentCandidate(
                title="Implement Firebase",
                status="accepted",
                related_decision_ids=["firebase"],
                evidence=[ref("seg-2")],
            )
        ],
    )
    result = reconcile_analysis(analysis, {"seg-1": 0, "seg-2": 1})
    assert result.commitments[0].status == "uncertain"
    assert result.commitments[0].related_decision_ids == [result.decisions[0].candidate_id]


def test_explicit_supersession_link_preserves_relationship_and_cancels_old_commitment():
    analysis = MeetingAnalysis(
        decisions=[
            DecisionCandidate(
                candidate_id="firebase",
                title="Use Firebase",
                status="confirmed",
                evidence=[ref("seg-1")],
            ),
            DecisionCandidate(
                candidate_id="keycloak",
                title="Use Keycloak",
                status="confirmed",
                supersedes=["firebase"],
                evidence=[ref("seg-2")],
            ),
        ],
        commitments=[
            CommitmentCandidate(
                title="Implement Firebase",
                status="accepted",
                related_decision_ids=["firebase"],
                evidence=[ref("seg-1")],
            )
        ],
    )
    result = reconcile_analysis(analysis, {"seg-1": 0, "seg-2": 1})
    assert result.decisions[0].status == "superseded"
    assert result.decisions[1].supersedes == [result.decisions[0].candidate_id]
    assert result.commitments[0].status == "uncertain"
