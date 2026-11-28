from fastapi import UploadFile

from backend.core.config import settings
from backend.modules.ai.speech.providers.base import SpeechError, SpeechProvider
from backend.modules.ai.speech.providers.openai import OpenAISpeechProvider
from backend.modules.ai.speech.schemas import TranscriptionResponse

# Browser recording containers. These signatures are a prefilter, not a media decoder.
_WEBM = b"\x1a\x45\xdf\xa3"


def _audio_format(audio: bytes) -> tuple[str, str]:
    if audio.startswith(_WEBM):
        return "recording.webm", "audio/webm"
    if audio[4:8] == b"ftyp":
        return "recording.m4a", "audio/mp4"
    if audio.startswith(b"OggS"):
        return "recording.ogg", "audio/ogg"
    if audio.startswith(b"RIFF") and audio[8:12] == b"WAVE":
        return "recording.wav", "audio/wav"
    raise SpeechError(415, "Unsupported audio container")


class SpeechService:
    def __init__(self, provider: SpeechProvider | None = None) -> None:
        self.provider = provider if provider is not None else OpenAISpeechProvider()

    async def transcribe(self, file: UploadFile) -> TranscriptionResponse:
        if not settings.STT_ENABLED:
            raise SpeechError(404, "Speech transcription is disabled")
        if file.size is not None and file.size > settings.STT_MAX_AUDIO_BYTES:
            raise SpeechError(413, "Recording is too large")
        audio = await file.read(settings.STT_MAX_AUDIO_BYTES + 1)
        if not audio:
            raise SpeechError(422, "Recording is empty")
        if len(audio) > settings.STT_MAX_AUDIO_BYTES:
            raise SpeechError(413, "Recording is too large")
        filename, content_type = _audio_format(audio)
        return await self.provider.transcribe(audio, filename, content_type)
