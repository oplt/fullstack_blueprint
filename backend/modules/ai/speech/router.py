import asyncio
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from backend.modules.ai.dependencies import enforce_speech_rate_limit
from backend.modules.ai.speech.providers.base import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse
from backend.modules.ai.speech.service import SpeechService
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_user,
)
from backend.modules.identity.models import User

router = APIRouter(prefix="/audio", tags=["speech"])

_DISCONNECT_POLL_SECONDS = 0.5


async def _run_until_disconnect(request: Request, task: asyncio.Task[TranscriptionResponse]):
    while True:
        done, _ = await asyncio.wait({task}, timeout=_DISCONNECT_POLL_SECONDS)
        if done:
            return task.result()
        if await request.is_disconnected():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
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
    task = asyncio.create_task(
        SpeechService().transcribe(
            file,
            user_id=current_user.id,
            organization_id=organization_id,
        )
    )
    try:
        return await _run_until_disconnect(request, task)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except asyncio.CancelledError as exc:
        raise HTTPException(status_code=499, detail="Transcription was cancelled") from exc
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await file.close()
