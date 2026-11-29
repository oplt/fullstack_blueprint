"""Request-scoped speech transcription API.

This compatibility endpoint returns a synchronous transcription response.
Durable, reconnectable processing requires a separate persisted job API.
"""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from backend.modules.ai.dependencies import enforce_speech_rate_limit
from backend.modules.ai.speech.provider import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse
from backend.modules.ai.speech.service import SpeechService
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_user,
)
from backend.modules.identity.models import User

router = APIRouter(prefix="/audio", tags=["speech"])

_DISCONNECT_POLL_SECONDS = 0.5


async def _run_until_disconnect(
    request: Request,
    task: asyncio.Task[TranscriptionResponse],
) -> TranscriptionResponse:
    """Wait for the result or a client disconnect without cancelling twice."""
    while True:
        done, _ = await asyncio.wait({task}, timeout=_DISCONNECT_POLL_SECONDS)
        if task in done:
            return task.result()

        if await request.is_disconnected():
            # Completion wins if the task finished during the disconnect check.
            if task.done():
                return task.result()
            raise HTTPException(status_code=499, detail="Client closed request")


@router.post(
    "/transcriptions",
    response_model=TranscriptionResponse,
    dependencies=[Depends(enforce_speech_rate_limit)],
)
async def transcribe_audio(
    request: Request,
    file: Annotated[UploadFile, File()],
    current_user: User = Depends(get_current_user),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> TranscriptionResponse:
    task: asyncio.Task[TranscriptionResponse] | None = None
    try:
        task = asyncio.create_task(
            SpeechService().transcribe(
                file,
                user_id=current_user.id,
                organization_id=organization_id,
            )
        )
        return await _run_until_disconnect(request, task)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        # Do not translate server cancellation into an HTTP response. Let it
        # propagate after cooperative cleanup. Only an observed client
        # disconnect is mapped to 499 by _run_until_disconnect.
        try:
            if task is not None:
                if not task.done():
                    task.cancel()
                # Join the task and retrieve its exception, including when it
                # failed concurrently with a disconnect. Cleanup must not
                # replace the original response or exception.
                await asyncio.gather(task, return_exceptions=True)
        finally:
            # The service may still be reading the upload during cancellation.
            # Close only after its coroutine has been joined.
            await file.close()
