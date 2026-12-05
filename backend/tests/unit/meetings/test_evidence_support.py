"""Conservative support gate for published meeting candidates."""

from backend.modules.meetings.analysis_contracts import (
    CommitmentCandidate,
    DecisionCandidate,
    EvidenceRef,
    MeetingAnalysis,
)
from backend.modules.meetings.evidence import downgrade_unsupported_candidates

SEGMENTS = [
    {"id": "seg-1", "start_ms": 0, "end_ms": 1000, "text": "We will use PostgreSQL for storage."},
    {"id": "seg-2", "start_ms": 1000, "end_ms": 2000, "text": "Lunch is at noon."},
]


def test_confirmed_decision_without_supporting_evidence_is_downgraded():
    analysis = MeetingAnalysis(
        decisions=[
            DecisionCandidate(
                title="Adopt PostgreSQL",
                status="confirmed",
                evidence=[EvidenceRef(segment_id="seg-1")],
            ),
            DecisionCandidate(
                title="Delete the production database",
                status="confirmed",
                evidence=[EvidenceRef(segment_id="seg-2")],
            ),
        ]
    )
    downgrade_unsupported_candidates(analysis, SEGMENTS)
    assert analysis.decisions[0].status == "confirmed"
    assert analysis.decisions[1].status == "unresolved"


def test_accepted_commitment_without_supporting_evidence_is_uncertain():
    analysis = MeetingAnalysis(
        commitments=[
            CommitmentCandidate(
                title="Use PostgreSQL storage",
                status="accepted",
                evidence=[EvidenceRef(segment_id="seg-1")],
            ),
            CommitmentCandidate(
                title="Buy a new office",
                status="accepted",
                evidence=[EvidenceRef(segment_id="seg-2")],
            ),
        ]
    )
    downgrade_unsupported_candidates(analysis, SEGMENTS)
    assert analysis.commitments[0].status == "accepted"
    assert analysis.commitments[1].status == "uncertain"
