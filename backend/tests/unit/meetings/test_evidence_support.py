"""Semantic verification sees negation, corrections and multilingual evidence."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.meetings.analysis_contracts import (
    DecisionCandidate,
    EvidenceRef,
    MeetingAnalysis,
)
from backend.modules.meetings.reconciliation import reconcile_with_model

SEGMENTS = [
    {"id": "seg-1", "start_ms": 0, "end_ms": 1000, "text": "We will use PostgreSQL for storage."},
    {"id": "seg-2", "start_ms": 1000, "end_ms": 2000, "text": "Lunch is at noon."},
]


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["We decided not to migrate the database.", "DB移行はしません。"])
async def test_verifier_receives_full_context_and_controls_semantic_status(text):
    segments = [
        {**SEGMENTS[0], "text": text},
        {**SEGMENTS[1], "text": "The earlier proposal is cancelled."},
    ]
    analysis = MeetingAnalysis(
        decisions=[
            DecisionCandidate(
                title="Migrate DB",
                status="confirmed",
                evidence=[EvidenceRef(segment_id="seg-1")],
            ),
        ]
    )
    verified = analysis.model_copy(deep=True)
    verified.decisions[0].status = "rejected"
    generate = AsyncMock(
        return_value=AiProviderResponse(
            provider_key="test", model="test", output_json=verified.model_dump()
        )
    )
    result = await reconcile_with_model(
        gateway=SimpleNamespace(generate=generate),
        model="test",
        provider_key="test",
        analysis=analysis,
        positions={"seg-1": 0, "seg-2": 1},
        count_tokens=len,
        max_tokens=50_000,
        max_output_tokens=1000,
        segments=segments,
    )
    payload = json.loads(generate.await_args.args[0].messages[-1].content)
    assert payload["canonical_evidence"] == segments
    assert result.decisions[0].status == "rejected"
