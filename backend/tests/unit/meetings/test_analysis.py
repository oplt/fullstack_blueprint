"""Meeting extraction is policy-aware and rejects invented evidence."""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest
from backend.core.config import settings
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.meetings.analysis import (
    MeetingAnalysisService,
    MeetingAnalysisUnavailable,
)
from backend.modules.meetings.analysis_contracts import (
    DecisionCandidate,
    EvidenceRef,
    MeetingAnalysis,
)


class _Provider:
    key = "local"
    base_url = None


class _Providers:
    def descriptors(self):
        return [{"key": "local", "available": True}]

    def get(self, _key):
        return _Provider()


class _Gateway:
    def __init__(self, output: dict) -> None:
        self.output = output
        self.requests = []
        self.providers = _Providers()
        self.models = SimpleNamespace(
            route=lambda *_args, **_kwargs: SimpleNamespace(
                provider_key="local", model_id="local-model"
            )
        )

    def select(self, *_args, **_kwargs):
        return _Provider(), SimpleNamespace(model_id="local-model"), "local-model"

    async def generate(self, request):
        self.requests.append(request)
        return AiProviderResponse(
            provider_key="local",
            model=request.model,
            output_json=self.output,
            output_text="",
        )


def segments() -> list[dict]:
    return [
        {
            "id": "seg-1",
            "start_ms": 0,
            "end_ms": 1000,
            "text": "We agreed to adopt Keycloak.",
            "speaker": "Speaker 1",
        }
    ]


def analysis_payload(segment_id: str = "seg-1") -> dict:
    return MeetingAnalysis(
        summary="The team adopted Keycloak.",
        decisions=[
            DecisionCandidate(
                title="Adopt Keycloak",
                status="confirmed",
                evidence=[EvidenceRef(segment_id=segment_id)],
            )
        ],
    ).model_dump(mode="json")


@pytest.mark.asyncio
async def test_single_chunk_without_candidates_uses_one_model_call():
    gateway = _Gateway(MeetingAnalysis(summary="A new project was suggested.").model_dump())
    service = MeetingAnalysisService(
        gateway=gateway,
        policy=ProcessingPolicy.LOCAL_ONLY,
        chunk_tokens=8000,
    )
    transcript = [{**segments()[0], "text": "Start a new project."}]

    result = await service.analyze(transcript, meeting_date=date(2026, 12, 1))

    assert result.summary == "A new project was suggested."
    assert result.decisions == []
    assert result.commitments == []
    assert len(gateway.requests) == 1


@pytest.mark.asyncio
async def test_local_only_meeting_uses_a_compliant_structured_model():
    gateway = _Gateway(analysis_payload())
    service = MeetingAnalysisService(
        gateway=gateway,
        policy=ProcessingPolicy.LOCAL_ONLY,
        concurrency=1,
        chunk_tokens=8000,
        overlap_segments=0,
    )

    result = await service.analyze(segments(), meeting_date=date(2026, 12, 1))

    assert result.decisions[0].title == "Adopt Keycloak"
    assert result.decisions[0].evidence[0].segment_id == "seg-1"
    assert result.decisions[0].status == "unresolved"
    assert len(gateway.requests) == 1
    assert gateway.requests[0].metadata["provider_key"] == "local"


@pytest.mark.asyncio
async def test_invented_evidence_fails_extraction():
    gateway = _Gateway(analysis_payload("seg-invented"))
    service = MeetingAnalysisService(
        gateway=gateway,
        policy=ProcessingPolicy.CLOUD_ALLOWED,
        concurrency=1,
        chunk_tokens=8000,
        overlap_segments=0,
        max_attempts=1,
    )

    with pytest.raises(MeetingAnalysisUnavailable):
        await service.analyze(segments(), meeting_date=date(2026, 12, 1))


@pytest.mark.asyncio
async def test_reconciliation_cannot_invent_canonical_evidence():
    gateway = _Gateway(analysis_payload())
    original_generate = gateway.generate

    async def generate(request):
        if gateway.requests:
            gateway.output = analysis_payload("invented-after-extraction")
        return await original_generate(request)

    gateway.generate = generate
    result = await MeetingAnalysisService(
        gateway=gateway, policy=ProcessingPolicy.LOCAL_ONLY
    ).analyze(segments(), meeting_date=date(2026, 12, 1))
    assert all(
        ref.segment_id == "seg-1" for candidate in result.decisions for ref in candidate.evidence
    )
    assert all(candidate.status != "confirmed" for candidate in result.decisions)


@pytest.mark.asyncio
async def test_cached_chunk_evidence_is_revalidated():
    gateway = _Gateway(analysis_payload())
    service = MeetingAnalysisService(gateway=gateway, policy=ProcessingPolicy.LOCAL_ONLY)
    with pytest.raises(ValueError, match="Unknown"):
        await service.analyze(
            segments(),
            meeting_date=date(2026, 12, 1),
            cached={0: MeetingAnalysis.model_validate(analysis_payload("wrong-snapshot"))},
        )
    assert gateway.requests == []


@pytest.mark.asyncio
async def test_full_request_budget_rejects_before_model_dispatch():
    gateway = _Gateway(analysis_payload())
    service = MeetingAnalysisService(
        gateway=gateway, policy=ProcessingPolicy.LOCAL_ONLY, chunk_tokens=10
    )
    with pytest.raises(MeetingAnalysisUnavailable, match="budget"):
        await service.analyze(segments(), meeting_date=date(2026, 12, 1))
    assert gateway.requests == []


@pytest.mark.asyncio
async def test_missing_segments_cannot_publish_empty_insights():
    gateway = _Gateway(analysis_payload())
    service = MeetingAnalysisService(gateway=gateway, policy=ProcessingPolicy.LOCAL_ONLY)

    with pytest.raises(MeetingAnalysisUnavailable, match="requires transcript segments"):
        await service.analyze([], meeting_date=date(2026, 12, 1))

    assert gateway.requests == []


@pytest.mark.asyncio
async def test_total_budget_uses_selected_model_token_counter(monkeypatch):
    gateway = _Gateway(analysis_payload())
    service = MeetingAnalysisService(gateway=gateway, policy=ProcessingPolicy.LOCAL_ONLY)
    service.provider_key = "local"
    service.model_name = "local-model"
    service.count_tokens = lambda _text: 51
    monkeypatch.setattr(service, "plan_chunks", lambda _segments: [segments()])
    monkeypatch.setattr(settings, "MEETING_ANALYSIS_MAX_TOTAL_TOKENS", 50)

    with pytest.raises(MeetingAnalysisUnavailable, match="total budget"):
        await service.analyze(segments(), meeting_date=date(2026, 12, 1))

    assert gateway.requests == []


@pytest.mark.asyncio
async def test_chunk_extraction_creates_only_bounded_worker_tasks(monkeypatch):

    service = MeetingAnalysisService(
        gateway=_Gateway(analysis_payload()), policy=ProcessingPolicy.LOCAL_ONLY, concurrency=2
    )
    service.provider_key, service.model_name = "local", "local-model"
    monkeypatch.setattr(service, "plan_chunks", lambda _segments: [segments()] * 100)
    started = asyncio.Event()
    active = set()

    async def extract(**_kwargs):
        active.add(asyncio.current_task())
        if len(active) == 2:
            started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(service, "_extract_chunk", extract)
    before = asyncio.all_tasks()
    task = asyncio.create_task(service.analyze(segments(), meeting_date=date(2026, 12, 1)))
    await started.wait()
    spawned = asyncio.all_tasks() - before - {task}
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(spawned) == 2
    assert not (asyncio.all_tasks() - before)
