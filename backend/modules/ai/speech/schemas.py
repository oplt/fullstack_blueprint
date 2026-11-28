from pydantic import BaseModel


class TranscriptionResponse(BaseModel):
    text: str
    provider: str
    model: str
