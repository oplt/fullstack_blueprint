"""P1: bounded PCM live streaming session helpers."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.core.config import settings
from backend.modules.speech import streaming
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import TranscriptionResponse


def test_session_append_reset_and_revision() -> None:
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    session.append(b"\x00\x00" * 10)
    session.revision = 4
    assert session.buffer_bytes == 20
    session.reset()
    assert session.buffer_bytes == 0
    assert session.revision == 0


def test_should_flush_uses_sample_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_LIVE_WINDOW_SECONDS", 1.0)
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    session.append(b"\x00\x00" * 100)
    assert not session.should_flush()
    session.append(b"\x00\x00" * 16_000)
    assert session.should_flush()


def test_sequence_duplicate_detection() -> None:
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    assert session.accept_sequence(1)
    assert not session.accept_sequence(1)
    assert not session.accept_sequence(0)
    assert session.accept_sequence(2)


def test_origin_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CORS_ALLOWED_ORIGINS", ["https://app.example"])
    assert streaming.origin_is_allowed("https://app.example", "api.example")
    assert not streaming.origin_is_allowed("https://evil.example", "app.example")
    assert not streaming.origin_is_allowed(None, "app.example")


def test_event_is_json() -> None:
    payload = json.loads(streaming.event("transcript.partial", {"text": "hi"}))
    assert payload == {"type": "transcript.partial", "text": "hi"}


@pytest.mark.asyncio
async def test_transcribe_live_marks_partial_then_final(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeEngine:
        async def transcribe_pcm(self, *_args, **_kwargs):
            return SimpleNamespace(
                response=TranscriptionResponse(
                    text="hello",
                    provider="test",
                    model="test",
                    duration_ms=1000,
                    segments=[],
                )
            )

    monkeypatch.setattr(streaming, "TranscriptionEngine", _FakeEngine)
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    session.append(b"\x00\x00" * 16_000)

    partial = await streaming.transcribe_live(session, final=False)
    final = await streaming.transcribe_live(session, final=True)

    assert partial.status == "partial"
    assert final.status == "final"
    assert final.revision >= 1


@pytest.mark.asyncio
async def test_transcribe_live_requires_audio() -> None:
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    with pytest.raises(SpeechError):
        await streaming.transcribe_live(session, final=True)
