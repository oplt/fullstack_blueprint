"""Token-budgeted transcript chunking preserves complete coverage."""

from __future__ import annotations

from itertools import pairwise

import pytest
from backend.core.vectors import estimate_tokens
from backend.modules.meetings.chunking import chunk_transcript, format_segment


def segments() -> list[dict]:
    return [
        {
            "id": f"seg-{index}",
            "start_ms": index * 1000,
            "end_ms": (index + 1) * 1000,
            "text": " ".join(f"word{index}_{token}" for token in range(40)),
            "speaker": f"Speaker {index % 2 + 1}",
        }
        for index in range(8)
    ]


def test_chunks_cover_every_segment_in_order():
    source = segments()
    chunks = chunk_transcript(
        source, count_tokens=estimate_tokens, max_tokens=120, overlap_segments=1
    )
    assert len(chunks) > 1
    seen = [segment["id"] for chunk in chunks for segment in chunk]
    assert set(seen) == {segment["id"] for segment in source}
    assert seen[0] == "seg-0"
    assert seen[-1] == "seg-7"


def test_overlap_is_bounded_by_configured_segments():
    chunks = chunk_transcript(
        segments(), count_tokens=estimate_tokens, max_tokens=120, overlap_segments=1
    )
    for previous, following in pairwise(chunks):
        previous_ids = {segment["id"] for segment in previous}
        shared = [segment["id"] for segment in following if segment["id"] in previous_ids]
        assert len(shared) <= 1


def test_oversized_segment_is_subdivided_without_losing_identity():
    source = [
        {
            "id": "seg-long",
            "start_ms": 0,
            "end_ms": 5000,
            "text": " ".join(f"token{index}" for index in range(500)),
            "speaker": "Speaker 1",
        }
    ]
    chunks = chunk_transcript(
        source, count_tokens=estimate_tokens, max_tokens=80, overlap_segments=0
    )
    assert len(chunks) > 1
    pieces = [segment for chunk in chunks for segment in chunk]
    assert {segment["id"] for segment in pieces} == {"seg-long"}
    assert all(estimate_tokens(format_segment(piece)) <= 80 for piece in pieces)
    assert "".join(piece["text"] for piece in pieces) == source[0]["text"]


def test_invalid_configuration_is_rejected():
    with pytest.raises(ValueError):
        chunk_transcript([], count_tokens=estimate_tokens, max_tokens=0)
    with pytest.raises(ValueError):
        chunk_transcript([], count_tokens=estimate_tokens, max_tokens=100, overlap_segments=-1)


def test_oversized_unspaced_segment_preserves_exact_text():
    text = "漢字" * 500
    chunks = chunk_transcript(
        [{"id": "long", "text": text, "speaker": "A", "start_ms": 0, "end_ms": 1}],
        count_tokens=len,
        max_tokens=100,
        overlap_segments=0,
    )
    assert "".join(piece["text"] for chunk in chunks for piece in chunk) == text
    assert all(len(format_segment(piece)) <= 100 for chunk in chunks for piece in chunk)
