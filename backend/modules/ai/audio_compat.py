"""Temporary backward-compatible speech transcription route.

The canonical implementation lives in ``backend.modules.speech``. This route is
kept only so existing clients can migrate; it delegates fully to the speech
service and contains no independent transcription logic.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.db.dependencies import get_db
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_principal,
)
from backend.modules.identity.public import Principal
from backend.modules.speech.admission import enforce_speech_rate_limit
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import TranscriptionResponse
from backend.modules.speech.service import SpeechService

router = APIRouter()


@router.post(
    "/transcriptions",
    response_model=TranscriptionResponse,
    dependencies=[Depends(enforce_speech_rate_limit)],
)
async def transcribe_audio(
    file: Annotated[UploadFile, File()],
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> TranscriptionResponse:
    try:
        return await SpeechService(db).transcribe_upload(
            file,
            user_id=current_user.id,
            organization_id=organization_id,
            mode="dictation",
        )
    except SpeechError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    finally:
        await file.close()
