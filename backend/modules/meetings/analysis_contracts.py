"""Structured meeting-analysis contracts.

The model extracts human-readable references and transcript evidence only.
Application user IDs, deadlines and executable operations are resolved by the
backend after validation.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DecisionStatus = Literal["proposed", "confirmed", "rejected", "superseded", "unresolved"]
CommitmentStatus = Literal["suggested", "accepted", "rejected", "cancelled", "uncertain"]


class AnalysisContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceRef(AnalysisContract):
    segment_id: str = Field(min_length=1, max_length=64)
    speaker_label: str | None = Field(default=None, max_length=128)


class DecisionCandidate(AnalysisContract):
    candidate_id: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    rationale: str | None = Field(default=None, max_length=4000)
    status: DecisionStatus = "proposed"
    supersedes: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=20)

    @property
    def evidence_ids(self) -> list[str]:
        return [item.segment_id for item in self.evidence]


class CommitmentCandidate(AnalysisContract):
    candidate_id: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    status: CommitmentStatus = "suggested"
    first_person: bool = False
    assignee_mention: str | None = Field(default=None, max_length=255)
    speaker_label: str | None = Field(default=None, max_length=128)
    due_date_mention: str | None = Field(default=None, max_length=128)
    priority: Literal["low", "medium", "high"] = "medium"
    related_decision_ids: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=20)

    @property
    def evidence_ids(self) -> list[str]:
        return [item.segment_id for item in self.evidence]


class MeetingAnalysis(AnalysisContract):
    summary: str = Field(default="", max_length=8000)
    topics: list[str] = Field(default_factory=list, max_length=50)
    decisions: list[DecisionCandidate] = Field(default_factory=list, max_length=100)
    commitments: list[CommitmentCandidate] = Field(default_factory=list, max_length=100)
    open_questions: list[str] = Field(default_factory=list, max_length=50)
    risks: list[str] = Field(default_factory=list, max_length=50)
