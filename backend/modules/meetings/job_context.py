"""Current policy and immutable input matching for meeting workers."""

from __future__ import annotations

import hashlib
import json

from backend.core.config import settings
from backend.core.processing_policy import recording_policy, strictest
from backend.modules.identity.organizations.policy import resolve_for_organization
from backend.modules.meetings.analysis_contracts import MeetingAnalysis
from backend.modules.meetings.analysis_prompts import MEETING_ANALYSIS_PROMPT_VERSION
from backend.modules.projects.service import ProjectsService
from backend.modules.speech.provider import SpeechError


def require_analysis_enabled() -> None:
    if not (
        settings.MEETINGS_ENABLED and settings.MEETING_ANALYSIS_ENABLED and settings.AI_ENABLED
    ):
        raise SpeechError(409, "Meeting analysis is disabled")


async def current_meeting_policy(service, meeting):
    require_analysis_enabled()
    await service._owned(meeting.id, meeting.user_id, meeting.organization_id)
    if meeting.organization_id and not await service.organizations.get_membership(
        meeting.organization_id, meeting.user_id
    ):
        raise SpeechError(403, "Organization access denied")
    if meeting.project_id:
        await ProjectsService(service.db).get_project(meeting.user_id, meeting.project_id)
    policy = await resolve_for_organization(service.db, meeting.organization_id)
    if meeting.recording_id:
        recording = await service.speech.get_recording(
            meeting.recording_id, meeting.user_id, organization_id=meeting.organization_id
        )
        if recording is None or recording.mode != "meeting" or recording.status != "completed":
            raise SpeechError(409, "Meeting recording is not finalized")
        policy = strictest(policy, recording_policy(recording))
    return policy


def chunk_digest(chunk, *, provider, model, policy) -> str:
    return hashlib.sha256(
        json.dumps(
            {
                "segments": chunk,
                "provider": provider,
                "model": model,
                "policy": policy.value,
                "prompt_version": MEETING_ANALYSIS_PROMPT_VERSION,
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def matching_cached_chunks(rows, chunks, *, provider, model, policy) -> dict[int, MeetingAnalysis]:
    return {
        row.chunk_index: MeetingAnalysis.model_validate(row.output_json)
        for row in rows
        if 0 <= row.chunk_index < len(chunks)
        and row.output_json is not None
        and row.input_digest
        == chunk_digest(chunks[row.chunk_index], provider=provider, model=model, policy=policy)
    }
