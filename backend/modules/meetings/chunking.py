"""Token-budgeted transcript chunking with provenance-preserving subdivision."""

from __future__ import annotations

from collections.abc import Callable


def format_segment(segment: dict) -> str:
    speaker = segment.get("speaker") or segment.get("speaker_label") or segment.get("speaker_id")
    return (
        f"[{segment['id']}] "
        f"{segment.get('start_ms', 0)}-{segment.get('end_ms', 0)}ms "
        f"{speaker or 'Unknown'}: "
        f"{segment.get('text', '')}"
    )


def _split_segment(
    segment: dict, *, count_tokens: Callable[[str], int], max_tokens: int
) -> list[dict]:
    """Split an oversized segment without losing its canonical evidence ID."""

    text = str(segment.get("text") or "")
    pieces: list[dict] = []
    offset = 0
    while offset < len(text):
        low, high = 0, len(text) - offset
        while low < high:
            middle = (low + high + 1) // 2
            candidate = {**segment, "text": text[offset : offset + middle]}
            if count_tokens(format_segment(candidate)) <= max_tokens:
                low = middle
            else:
                high = middle - 1
        if low == 0:
            raise ValueError("Segment metadata cannot fit within the token budget")
        end = offset + low
        pieces.append(
            {
                **segment,
                "text": text[offset:end],
                "source_start_char": offset,
                "source_end_char": end,
            }
        )
        offset = end
    if not pieces:
        raise ValueError("Segment metadata cannot fit within the token budget")
    return pieces


def chunk_transcript(
    segments: list[dict],
    *,
    count_tokens: Callable[[str], int],
    max_tokens: int,
    overlap_segments: int = 4,
) -> list[list[dict]]:
    """Return chronological chunks that together cover the full transcript."""

    if max_tokens <= 0 or overlap_segments < 0:
        raise ValueError("Invalid chunk configuration")

    pieces: list[dict] = []
    for segment in segments:
        formatted = format_segment(segment)
        size = count_tokens(formatted)
        if size > max_tokens:
            pieces.extend(_split_segment(segment, count_tokens=count_tokens, max_tokens=max_tokens))
        else:
            pieces.append(segment)

    chunks: list[list[dict]] = []
    current: list[dict] = []
    used_tokens = 0

    for segment in pieces:
        formatted = format_segment(segment)
        size = count_tokens(formatted)

        if current and used_tokens + size > max_tokens:
            chunks.append(current)
            current = current[-overlap_segments:] if overlap_segments else []
            used_tokens = sum(count_tokens(format_segment(item)) for item in current)
            while current and used_tokens + size > max_tokens:
                removed = current.pop(0)
                used_tokens -= count_tokens(format_segment(removed))
        current.append(segment)
        used_tokens += size

    if current:
        chunks.append(current)
    return chunks
