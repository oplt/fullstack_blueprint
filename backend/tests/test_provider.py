from typing import Any

import pytest
from pydantic import SecretStr

from backend.core.config import settings
from backend.modules.ai import reliability
from backend.modules.ai.reliability import CircuitBreaker
from backend.modules.ai.speech import provider as provider_module
from backend.modules.ai.speech.provider import ConfigurableSpeechProvider as SpeechProvider
from backend.modules.ai.speech.provider import SpeechError


class _Response:
    def __init__(self, status_code: int, content: bytes = b"") -> None:
        self.status_code = status_code
        self.content = content
        self.headers: dict[str, str] = {}

    @property
    def is_error(self) -> bool:
        return self.status_code >= 400


class _Client:
    def __init__(self, response: _Response) -> None:
        self.response = response

    async def post(self, *_args: Any, **_kwargs: Any) -> _Response:
        return self.response


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "STT_ENGINE", "http")
    monkeypatch.setattr(settings, "STT_API_KEY", SecretStr("test-key"))
    monkeypatch.setattr(settings, "STT_HTTP_PROVIDER", "openai")
    monkeypatch.setattr(settings, "STT_HTTP_MODEL", "test-model")
    monkeypatch.setattr(settings, "STT_HTTP_VERBOSE_JSON", False)
    monkeypatch.setattr(
        provider_module,
        "provider_http_client",
        lambda _base_url: _Client(_Response(200, b'{"text": " hello "}')),
    )
    monkeypatch.setattr(
        reliability,
        "_breakers",
        CircuitBreaker(failure_threshold=100, cooldown_seconds=0),
    )
    yield


@pytest.mark.asyncio
async def test_transcription_success():
    result = await SpeechProvider().transcribe(b"audio", "recording.webm", "audio/webm")
    assert result.text == "hello"
    assert result.provider == "openai"
    assert result.model == "test-model"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "expected"),
    [(429, 429), (401, 503), (400, 422), (500, 502), (504, 504)],
)
async def test_provider_status_mapping(monkeypatch, status_code, expected):
    monkeypatch.setattr(
        provider_module,
        "provider_http_client",
        lambda _base_url: _Client(_Response(status_code, b"{}")),
    )
    with pytest.raises(SpeechError) as error:
        await SpeechProvider().transcribe(b"audio", "recording.webm", "audio/webm")
    assert error.value.status_code == expected


@pytest.mark.asyncio
async def test_invalid_provider_payload(monkeypatch):
    monkeypatch.setattr(
        provider_module,
        "provider_http_client",
        lambda _base_url: _Client(_Response(200, b"not-json")),
    )
    with pytest.raises(SpeechError) as error:
        await SpeechProvider().transcribe(b"audio", "recording.webm", "audio/webm")
    assert error.value.status_code == 502


@pytest.mark.asyncio
async def test_missing_configuration(monkeypatch):
    monkeypatch.setattr(settings, "STT_API_KEY", SecretStr(""))
    with pytest.raises(SpeechError) as error:
        await SpeechProvider().transcribe(b"audio", "recording.webm", "audio/webm")
    assert error.value.status_code == 503
