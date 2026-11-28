from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from backend.modules.ai.dependencies import enforce_ai_generation_rate_limit
from backend.modules.ai.speech.providers.base import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse
from backend.modules.ai.speech.service import SpeechService

router = APIRouter(prefix="/audio", tags=["speech"])


@router.post(
    "/transcriptions",
    response_model=TranscriptionResponse,
    dependencies=[Depends(enforce_ai_generation_rate_limit)],
)
async def transcribe_audio(file: Annotated[UploadFile, File()]) -> TranscriptionResponse:
    try:
        return await SpeechService().transcribe(file)
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        await file.close()
