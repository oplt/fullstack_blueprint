"""Phase 1: structured provider output, PCM passthrough and warmup."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from backend.core.config import settings
from backend.modules.ai import reliability
from backend.modules.ai.errors import AiErrorKind, AiProviderError
from backend.modules.ai.reliability import CircuitBreaker
from backend.modules.ai.speech import provider as provider_module


def _segment(text: str, start: float, end: float) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        start=start,
        end=end,
        avg_logprob=-0.1,
        no_speech_prob=0.01,
        words=[
            SimpleNamespace(
                word=text,
                start=start,
                end=end,
                probability=0.9,
            )
        ],
    )


class _FakeWhisper:
    def __init__(self) -> None:
        self.sources: list[Any] = []
        self.kwargs: dict[str, Any] = {}

    def transcribe(self, source: Any, **kwargs: Any):
        self.sources.append(source)
        self.kwargs = kwargs
        info = SimpleNamespace(language="en", language_probability=0.99, duration=2.5)
        segments = [_segment("hello", 0.0, 1.0), _segment("world", 1.0, 2.0)]
        return iter(segments), info


def test_local_transcription_returns_structured_segments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeWhisper()
    monkeypatch.setattr(provider_module, "_local_model", lambda: fake)
    monkeypatch.setattr(settings, "STT_WORD_TIMESTAMPS", True)

    result = provider_module._transcribe_local(b"wav", pcm=b"\x00\x00" * 16)

    assert result.text == "hello world"
    assert result.provider == "faster_whisper"
    assert result.language == "en"
    assert result.duration_ms == 2500
    assert [segment.text for segment in result.segments] == ["hello", "world"]
    assert result.segments[0].start_ms == 0
    assert result.segments[1].start_ms == 1000
    assert result.segments[0].words[0].text == "hello"


def test_local_transcription_prefers_validated_pcm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeWhisper()
    monkeypatch.setattr(provider_module, "_local_model", lambda: fake)

    provider_module._transcribe_local(b"unused-wav", pcm=b"\x01\x00" * 8)

    source = fake.sources[0]
    # A numpy array means faster-whisper does not decode the WAV a second time.
    assert str(source.dtype) == "float32"


def test_local_transcription_falls_back_to_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeWhisper()
    monkeypatch.setattr(provider_module, "_local_model", lambda: fake)

    provider_module._transcribe_local(b"wav-bytes", pcm=None)

    assert fake.sources[0].read() == b"wav-bytes"


class _Response:
    def __init__(self, payload: bytes, status_code: int = 200) -> None:
        self.status_code = status_code
        self.content = payload
        self.headers: dict[str, str] = {}

    @property
    def is_error(self) -> bool:
        return self.status_code >= 400


class _Client:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def post(self, *_args: Any, **kwargs: Any) -> _Response:
        self.calls.append(kwargs)
        return self.response


@pytest.fixture(autouse=True)
def _http_settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "STT_ENGINE", "http")
    monkeypatch.setattr(settings, "STT_HTTP_PROVIDER", "openai")
    monkeypatch.setattr(settings, "STT_HTTP_MODEL", "whisper-1")
    monkeypatch.setattr(settings, "STT_API_KEY", SecretStr("test-key"))
    monkeypatch.setattr(settings, "STT_BASE_URL", "https://example.test/v1")
    monkeypatch.setattr(settings, "STT_HTTP_VERBOSE_JSON", True)
    monkeypatch.setattr(
        reliability,
        "_breakers",
        CircuitBreaker(failure_threshold=100, cooldown_seconds=0),
    )


@pytest.mark.asyncio
async def test_http_verbose_response_is_structured(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = (
        b'{"text":" hi there ","language":"en","duration":1.5,'
        b'"segments":[{"id":0,"start":0.0,"end":1.5,"text":" hi there "}]}'
    )
    client = _Client(_Response(payload))
    monkeypatch.setattr(provider_module, "provider_http_client", lambda _url: client)

    result = await provider_module._transcribe_http(b"audio", "recording.webm", "audio/webm")

    assert result.text == "hi there"
    assert result.language == "en"
    assert result.duration_ms == 1500
    assert result.segments[0].text == "hi there"
    assert client.calls[0]["data"]["response_format"] == "verbose_json"


@pytest.mark.asyncio
async def test_http_falls_back_to_json_on_bad_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = [_Response(b"{}", 400), _Response(b'{"text":"fallback"}')]

    class _SequenceClient:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def post(self, *_args: Any, **kwargs: Any) -> _Response:
            self.calls.append(kwargs)
            return responses[len(self.calls) - 1]

    client = _SequenceClient()
    monkeypatch.setattr(provider_module, "provider_http_client", lambda _url: client)

    result = await provider_module._transcribe_http(b"audio", "recording.webm", "audio/webm")

    assert result.text == "fallback"
    assert len(client.calls) == 2
    assert client.calls[1]["data"]["response_format"] == "json"


@pytest.mark.asyncio
async def test_warmup_skips_http_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    def _load() -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(provider_module, "_local_model", _load)
    monkeypatch.setattr(settings, "STT_ENABLED", True)
    monkeypatch.setattr(settings, "STT_ENGINE", "http")

    await provider_module.ConfigurableSpeechProvider().warmup()

    assert called is False


def test_error_classification_is_stable() -> None:
    error = provider_module.SpeechError(
        429, "rate", kind=provider_module.SpeechErrorKind.RATE_LIMIT
    )
    assert error.kind == provider_module.SpeechErrorKind.RATE_LIMIT

    mapped = provider_module._speech_error(
        AiProviderError("x", kind=AiErrorKind.TIMEOUT, provider_key="openai")
    )
    assert mapped.status_code == 504
    assert mapped.kind == provider_module.SpeechErrorKind.TIMEOUT
