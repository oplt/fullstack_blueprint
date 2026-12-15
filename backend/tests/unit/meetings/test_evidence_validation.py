"""Evidence reconstruction validates exact canonical segment IDs."""

from __future__ import annotations

import pytest
from backend.modules.meetings.analysis_contracts import (
    CommitmentCandidate,
    DecisionCandidate,
    EvidenceRef,
)
from backend.modules.meetings.evidence import validate_candidates, validate_evidence


def segments() -> list[dict]:
    return [
        {
            "id": "seg-1",
            "start_ms": 0,
            "end_ms": 1000,
            "text": "We agreed on Keycloak.",
            "speaker": "Speaker 1",
        },
        {
            "id": "seg-2",
            "start_ms": 1000,
            "end_ms": 2000,
            "text": "I will prepare integration by Friday.",
            "speaker": "Speaker 3",
        },
    ]


def test_evidence_is_reconstructed_from_stored_segments():
    evidence = validate_evidence(["seg-2", "seg-1", "seg-2"], segments())
    assert [item["segment_id"] for item in evidence] == ["seg-2", "seg-1"]
    assert evidence[0]["text"] == "I will prepare integration by Friday."
    assert evidence[0]["speaker"] == "Speaker 3"
    assert evidence[0]["start_ms"] == 1000


def test_missing_or_unknown_evidence_is_rejected():
    with pytest.raises(ValueError, match="Missing"):
        validate_evidence([], segments())
    with pytest.raises(ValueError, match="Unknown"):
        validate_evidence(["seg-unknown"], segments())


def test_candidate_evidence_must_exist_in_the_snapshot():
    class Candidate:
        def __init__(self, evidence_ids: list[str]) -> None:
            self.evidence_ids = evidence_ids

    validate_candidates([Candidate(["seg-1"])], segments())
    with pytest.raises(ValueError):
        validate_candidates([Candidate(["seg-9"])], segments())


def test_candidate_cannot_attribute_evidence_to_another_speaker():
    candidate = DecisionCandidate(
        title="Keycloak", evidence=[EvidenceRef(segment_id="seg-1", speaker_label="Speaker 9")]
    )
    with pytest.raises(ValueError, match="speaker"):
        validate_candidates([candidate], segments())


def test_model_cannot_invent_assignee_or_deadline_mentions():
    candidate = CommitmentCandidate(
        title="Prepare integration",
        status="accepted",
        assignee_mention="Imaginary person",
        due_date_mention="2030-01-01",
        evidence=[EvidenceRef(segment_id="seg-2")],
    )
    with pytest.raises(ValueError, match="mention"):
        validate_candidates([candidate], segments())


def test_unknown_display_speaker_is_normalized_only_when_identity_is_missing():
    candidate = CommitmentCandidate(
        title="Prepare project proposal",
        speaker_label="Unknown",
        evidence=[EvidenceRef(segment_id="seg-1", speaker_label="Unknown")],
    )
    snapshot = [{**segments()[0], "speaker": None}]
    validate_candidates([candidate], snapshot)
    assert candidate.speaker_label is None
    assert candidate.evidence[0].speaker_label is None


def test_unknown_placeholder_cannot_replace_known_speaker():
    candidate = DecisionCandidate(
        title="Prepare proposal",
        evidence=[EvidenceRef(segment_id="seg-1", speaker_label="Unknown")],
    )
    with pytest.raises(ValueError, match="speaker"):
        validate_candidates([candidate], segments())


def test_named_speaker_cannot_be_invented_for_unidentified_segment():
    candidate = DecisionCandidate(
        title="Prepare proposal",
        evidence=[EvidenceRef(segment_id="seg-1", speaker_label="Alice")],
    )
    with pytest.raises(ValueError, match="speaker"):
        validate_candidates([candidate], [{**segments()[0], "speaker": None}])
