"""P0/P1: bounded live streaming session helpers."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from backend.core.config import settings
from backend.modules.speech import streaming
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import TranscriptionResponse


def test_session_append_reset_and_revision() -> None:
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    session.append(b"abc")
    session.revision = 4
    assert session.buffer_bytes == 3
    assert session.media_bytes() == b"abc"
    session.reset()
    assert session.buffer_bytes == 0
    assert session.revision == 0


def test_should_flush_uses_wall_clock_not_byte_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_LIVE_WINDOW_SECONDS", 1.0)
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    session.window_started_at = time.monotonic()
    assert not session.should_flush()
    session.window_started_at = time.monotonic() - 2
    assert session.should_flush()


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
        async def transcribe_bytes(self, *_args, **_kwargs):
            return SimpleNamespace(
                response=TranscriptionResponse(
                    text="hello",
                    provider="test",
                    model="test",
                    duration_ms=1000,
                )
            )

    monkeypatch.setattr(streaming, "TranscriptionEngine", _FakeEngine)
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    session.append(b"audio")

    partial = await streaming.transcribe_live(session, final=False)
    final = await streaming.transcribe_live(session, final=True)

    assert partial.status == "partial"
    assert final.status == "final"
    assert final.revision == 2


@pytest.mark.asyncio
async def test_transcribe_live_requires_audio() -> None:
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    with pytest.raises(SpeechError):
        await streaming.transcribe_live(session, final=True)
