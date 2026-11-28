from typing import Protocol

from backend.modules.ai.speech.schemas import TranscriptionResponse


class SpeechError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class SpeechProvider(Protocol):
    async def transcribe(
        self, audio: bytes, filename: str, content_type: str
    ) -> TranscriptionResponse: ...
