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
) -> None:
    if not recording_id and not transcript_id:
        return
    if not settings.STT_ENABLED:
        raise SpeechError(422, "Speech context is disabled")
    repo = SpeechRepository(db)
    if transcript_id:
        transcript = await repo.get_transcript_for_user(transcript_id, user_id)
        if transcript is None:
            raise SpeechError(403, "Transcript access denied")
        if recording_id and transcript.recording_id != recording_id:
            raise SpeechError(422, "Transcript/recording mismatch")
    if recording_id:
        recording = await repo.get_recording(recording_id, user_id)
        if recording is None:
            raise SpeechError(403, "Recording access denied")


async def context_policy(
    db, user_id: str, *, recording_id: str | None, transcript_id: str | None
) -> ProcessingPolicy:
    repo = SpeechRepository(db)
    if transcript_id:
        transcript = await repo.get_transcript_for_user(transcript_id, user_id)
        if transcript is not None:
            recording_id = transcript.recording_id
    if recording_id:
        recording = await repo.get_recording(recording_id, user_id)
        if recording is not None:
            return strictest(
                recording_policy(recording),
                await resolve_for_organization(db, recording.organization_id),
            )
    return resolve_policy()


async def explicit_transcript_context(
    db, user_id: str, transcript_id: str | None
) -> tuple[str | None, list[dict]]:
    if not transcript_id or not settings.STT_ENABLED:
        return None, []
    transcript = await SpeechRepository(db).get_transcript_for_user(transcript_id, user_id)
    if transcript is None:
        return None, []
    text = transcript.text[:12_000]
    return text, [
        {
            "id": transcript.id,
            "title": "Meeting transcript",
            "snippet": text[:240],
            "sourceType": "transcript",
            "recordingId": transcript.recording_id,
        }
    ]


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
