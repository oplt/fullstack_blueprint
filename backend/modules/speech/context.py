"""Authorization-aware speech context helpers for non-router consumers."""

from __future__ import annotations

from backend.core.config import settings
from backend.core.db.session import SessionLocal
from backend.core.processing_policy import (
    ProcessingPolicy,
    recording_policy,
    resolve_policy,
    strictest,
)
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.repository import SpeechRepository


async def validate_context_refs(
    db,
    user_id: str,
    *,
    recording_id: str | None,
    transcript_id: str | None,
    organization_id: str | None = None,
) -> None:
    """Validate selected speech references in the active workspace scope.

    A reference is either fully accessible in the selected scope or rejected.
    The helper never falls back from a missing organization recording to a
    personal one (or the reverse).
    """

    if not recording_id and not transcript_id:
        return
    if not settings.STT_ENABLED:
        raise SpeechError(422, "Speech context is disabled")
    repo = SpeechRepository(db)
    resolved_recording_id = recording_id
    if transcript_id:
        transcript = await repo.get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
        if transcript is None:
            raise SpeechError(403, "Transcript access denied")
        if recording_id and transcript.recording_id != recording_id:
            raise SpeechError(422, "Transcript/recording mismatch")
        resolved_recording_id = transcript.recording_id
    if resolved_recording_id:
        recording = await repo.get_recording(
            resolved_recording_id, user_id, organization_id=organization_id
        )
        if recording is None:
            raise SpeechError(403, "Recording access denied")


async def context_policy(
    db,
    user_id: str,
    *,
    recording_id: str | None,
    transcript_id: str | None,
    organization_id: str | None = None,
) -> ProcessingPolicy:
    """Resolve the strictest policy for a referenced speech resource.

    When a reference is supplied but cannot be loaded in the requested scope,
    this fails closed instead of silently downgrading to the default policy.
    """

    repo = SpeechRepository(db)
    if transcript_id:
        transcript = await repo.get_transcript_for_user(
            transcript_id, user_id, organization_id=organization_id
        )
        if transcript is None:
            raise SpeechError(403, "Transcript access denied")
        recording_id = transcript.recording_id
    policy = resolve_policy()
    if recording_id:
        recording = await repo.get_recording(recording_id, user_id, organization_id=organization_id)
        if recording is None:
            raise SpeechError(403, "Recording access denied")
        policy = strictest(
            policy,
            recording_policy(recording),
            await resolve_for_organization(db, recording.organization_id),
        )
    return policy


_MIN_TERM_LENGTH = 3
_MAX_TRANSCRIPT_SOURCES = 20


def _transcript_terms(query: str | None) -> set[str]:
    import re  # noqa: PLC0415
    import unicodedata  # noqa: PLC0415

    if not query:
        return set()
    normalized = unicodedata.normalize("NFKC", query.casefold())
    return {
        term
        for term in re.findall(rf"\w{{{_MIN_TERM_LENGTH},}}", normalized)
        if len(term) >= _MIN_TERM_LENGTH
    }


async def explicit_transcript_context(
    db,
    user_id: str,
    transcript_id: str | None,
    *,
    organization_id: str | None = None,
    query: str | None = None,
) -> tuple[str | None, list[dict]]:
    """Return query-relevant bounded transcript segments with provenance."""

    if not transcript_id or not settings.STT_ENABLED:
        return None, []
    repo = SpeechRepository(db)
    transcript = await repo.get_transcript_for_user(
        transcript_id, user_id, organization_id=organization_id
    )
    if transcript is None:
        raise SpeechError(403, "Transcript access denied")
    segments = await repo.list_segments(transcript.id)
    terms = _transcript_terms(query)
    selected = [
        segment
        for segment in segments
        if terms and any(term in (segment.text or "").casefold() for term in terms)
    ]
    if not selected:
        selected = segments
    budget = 12_000
    lines: list[str] = []
    sources: list[dict] = []
    for segment in selected:
        if budget <= 0 or len(sources) >= _MAX_TRANSCRIPT_SOURCES:
            break
        text = (segment.text or "").strip()
        if not text:
            continue
        line = f"[{segment.start_ms}-{segment.end_ms}] {text}"
        if len(line) > budget:
            line = line[:budget]
        lines.append(line)
        budget -= len(line) + 1
        sources.append(
            {
                "id": f"{transcript.id}:{segment.id}",
                "title": "Meeting transcript",
                "snippet": text[:240],
                "sourceType": "transcript",
                "recordingId": transcript.recording_id,
                "transcriptId": transcript.id,
                "transcriptVersion": transcript.version,
                "segmentId": segment.id,
                "startMs": segment.start_ms,
                "endMs": segment.end_ms,
            }
        )
    if not lines:
        fallback = transcript.text[:12_000]
        return fallback, [
            {
                "id": transcript.id,
                "title": "Meeting transcript",
                "snippet": fallback[:240],
                "sourceType": "transcript",
                "recordingId": transcript.recording_id,
                "transcriptId": transcript.id,
                "transcriptVersion": transcript.version,
            }
        ]
    return "\n".join(lines), sources


async def refresh_live_policy(session) -> None:
    if not session.organization_id and not session.recording_id:
        return
    async with SessionLocal() as db:
        policy = await resolve_for_organization(db, session.organization_id)
        if session.recording_id:
            recording = await SpeechRepository(db).get_recording(
                session.recording_id,
                session.user_id,
                organization_id=session.organization_id,
            )
            if recording is None:
                raise SpeechError(404, "Recording is no longer available")
            policy = strictest(policy, recording_policy(recording))
    session.processing_policy = strictest(
        resolve_policy(requested=session.processing_policy), policy
    ).value
