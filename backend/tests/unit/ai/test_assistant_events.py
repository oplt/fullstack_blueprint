"""Sanitized progress events and dynamic citation transport."""

from __future__ import annotations

import asyncio

from backend.modules.ai.assistant_events import AssistantProgressEvent, sanitize_sources
from backend.modules.ai.stream_routes import _drain_progress


def test_sanitize_sources_whitelists_bounds_and_deduplicates():
    raw = [
        {
            "id": "chunk-1",
            "title": "requirements.pdf",
            "snippet": "x" * 500,
            "sourceType": "document",
            "documentId": "doc-1",
            "pageNumber": 2,
            "secret": "should not leak",
        },
        {"id": "chunk-1", "title": "duplicate", "snippet": "dupe"},
        {"id": "chunk-2", "snippet": "missing title"},
        "not a dict",
    ]
    sources = sanitize_sources(raw)
    assert sources == [
        {
            "id": "chunk-1",
            "title": "requirements.pdf",
            "snippet": "x" * 240,
            "sourceType": "document",
            "documentId": "doc-1",
            "pageNumber": 2,
        }
    ]


def test_progress_drain_merges_citations_and_keeps_sequence_monotonic():
    queue: asyncio.Queue[AssistantProgressEvent] = asyncio.Queue()
    queue.put_nowait(
        AssistantProgressEvent(type="tool.started", run_id="run-1", tool_identifier="rag.search")
    )
    queue.put_nowait(
        AssistantProgressEvent(
            type="sources.updated",
            run_id="run-1",
            tool_identifier="rag.search",
            sources=[
                {
                    "id": "chunk-1",
                    "title": "requirements.pdf",
                    "sourceType": "document",
                }
            ],
        )
    )
    frames, sequence, sources = _drain_progress(queue, run_id="run-1", sequence=3, sources=[])
    assert sequence == 5
    assert sources[0]["id"] == "chunk-1"
    assert len(frames) == 2
    assert frames[0].startswith("event: tool.started")
    assert frames[1].startswith("event: sources")
    assert '"id":"chunk-1"' in frames[1]


def test_progress_drain_preserves_existing_sources():
    queue: asyncio.Queue[AssistantProgressEvent] = asyncio.Queue()
    queue.put_nowait(
        AssistantProgressEvent(
            type="sources.updated",
            run_id="run-1",
            sources=[{"id": "chunk-2", "title": "second.pdf"}],
        )
    )
    _frames, _sequence, sources = _drain_progress(
        queue,
        run_id="run-1",
        sequence=0,
        sources=[{"id": "chunk-1", "title": "first.pdf"}],
    )
    assert [source["id"] for source in sources] == ["chunk-1", "chunk-2"]


def test_dynamic_retrieval_failure_reaches_sse_without_sources():
    queue = asyncio.Queue()
    queue.put_nowait(
        AssistantProgressEvent(type="sources.updated", run_id="run-1", retrieval_degraded=True)
    )
    frames, _, _ = _drain_progress(queue, run_id="run-1", sequence=0, sources=[])
    assert '"retrieval_degraded":true' in frames[0]
