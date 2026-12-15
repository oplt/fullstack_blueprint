"""Validate model-cited evidence against the canonical transcript snapshot."""

from __future__ import annotations

import re
import unicodedata


def validate_evidence(
    evidence_ids: list[str],
    segments: list[dict],
) -> list[dict]:
    """Return stored evidence reconstructed from canonical segments.

    ID validation proves the model referenced a real segment; it is not a
    semantic-entailment check. High-impact proposals still require review.
    """

    index = {str(segment["id"]): segment for segment in segments}
    if not evidence_ids:
        raise ValueError("Missing transcript evidence")
    unknown = [item for item in evidence_ids if item not in index]
    if unknown:
        raise ValueError("Unknown transcript evidence")
    return [
        {
            "segment_id": segment_id,
            "speaker": index[segment_id].get("speaker") or index[segment_id].get("speaker_id"),
            "start_ms": index[segment_id]["start_ms"],
            "end_ms": index[segment_id]["end_ms"],
            "text": index[segment_id]["text"],
        }
        for segment_id in dict.fromkeys(evidence_ids)
    ]


def _speaker(segment: dict) -> str | None:
    return segment.get("speaker") or segment.get("speaker_label") or segment.get("speaker_id")


def _normalize_unknown_speaker(candidate, index: dict[str, dict]) -> None:
    for ref in getattr(candidate, "evidence", []):
        if _speaker(index[ref.segment_id]) is None and ref.speaker_label == "Unknown":
            ref.speaker_label = None
    if getattr(candidate, "speaker_label", None) == "Unknown" and all(
        _speaker(index[sid]) is None for sid in candidate.evidence_ids
    ):
        candidate.speaker_label = None


def validate_candidates(candidates: list, segments: list[dict]) -> None:
    """Fail extraction when any candidate lacks valid canonical evidence."""

    index = {str(segment["id"]): segment for segment in segments}
    for candidate in candidates:
        evidence_ids = candidate.evidence_ids
        if not evidence_ids:
            raise ValueError("Missing transcript evidence")
        if any(item not in index for item in evidence_ids):
            raise ValueError("Unknown transcript evidence")
        # Normalize only the exact display placeholder, never a claimed identity.
        _normalize_unknown_speaker(candidate, index)

        text = " ".join(str(index[sid].get("text", "")) for sid in evidence_ids).casefold()
        for field in ("assignee_mention", "due_date_mention"):
            mention = getattr(candidate, field, None)
            if mention and mention.strip().casefold() not in text:
                raise ValueError("Extracted mention is not supported by canonical evidence")
        for ref in getattr(candidate, "evidence", []):
            segment = index[ref.segment_id]
            speaker = (
                segment.get("speaker") or segment.get("speaker_label") or segment.get("speaker_id")
            )
            if ref.speaker_label and ref.speaker_label != speaker:
                raise ValueError("Evidence speaker does not match canonical transcript")
        speaker_label = getattr(candidate, "speaker_label", None)
        if speaker_label and not any(
            speaker_label
            == (
                index[sid].get("speaker")
                or index[sid].get("speaker_label")
                or index[sid].get("speaker_id")
            )
            for sid in evidence_ids
        ):
            raise ValueError("Commitment speaker does not match canonical transcript")


_MIN_SUPPORT_TERM_LENGTH = 4


def _support_terms(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKC", text.casefold())
    return {
        term
        for term in re.findall(rf"\w{{{_MIN_SUPPORT_TERM_LENGTH},}}", normalized)
        if len(term) >= _MIN_SUPPORT_TERM_LENGTH
    }


def evidence_supports_candidate(candidate, segments: list[dict]) -> bool:
    """Conservative lexical support gate after structural evidence validation.

    The reconciliation model performs the semantic pass. This guard prevents a
    candidate whose own title/rationale never appears in its cited evidence from
    being published as confirmed/accepted when the model omitted that check.
    """

    index = {str(segment["id"]): segment for segment in segments}
    evidence_text = " ".join(
        str(index[segment_id].get("text", ""))
        for segment_id in candidate.evidence_ids
        if segment_id in index
    )
    candidate_text = " ".join(
        str(value)
        for value in (
            getattr(candidate, "title", ""),
            getattr(candidate, "rationale", ""),
            getattr(candidate, "description", ""),
        )
        if value
    )
    expected = _support_terms(candidate_text)
    if not expected:
        return True
    return bool(expected.intersection(_support_terms(evidence_text)))


def downgrade_unsupported_candidates(analysis, segments: list[dict]) -> None:
    for decision in analysis.decisions:
        if decision.status == "confirmed" and not evidence_supports_candidate(decision, segments):
            decision.status = "unresolved"
    for commitment in analysis.commitments:
        if commitment.status == "accepted" and not evidence_supports_candidate(
            commitment, segments
        ):
            commitment.status = "uncertain"
