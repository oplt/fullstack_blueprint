"""Phase 4: live streaming session helpers and bounded cadence."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.core.config import settings
from backend.modules.ai.speech.provider import SpeechError
from backend.modules.ai.speech.schemas import TranscriptionResponse
from backend.modules.speech import streaming


def test_session_append_reset_and_revision() -> None:
    session = streaming.LiveSession(session_id="s1", user_id="u1")
    assert session.append(b"abc") == 3
    session.revision = 4
    assert session.bytes == b"abc"
    session.reset()
    assert session.bytes == b""
    assert session.revision == 0


def test_should_flush_uses_configured_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_STREAM_CHUNK_SECONDS", 1.0)
    assert streaming.should_flush(32_000)
    assert not streaming.should_flush(31_999)


def test_event_is_json() -> None:
    payload = json.loads(streaming.event("transcript.partial", {"text": "hi"}))
    assert payload == {"type": "transcript.partial", "text": "hi"}


@pytest.mark.asyncio
async def test_transcribe_live_marks_partial_then_final(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _inspect(*_args, **_kwargs):
        return SimpleNamespace(
            duration_seconds=1.0,
            normalized_audio=b"wav",
            normalized_pcm=b"\x00\x00",
        )

    monkeypatch.setattr(streaming, "inspect_audio", _inspect)

    class _Provider:
        async def transcribe(self, *_args, **_kwargs):
            return TranscriptionResponse(text="hello", provider="test", model="test")

    monkeypatch.setattr(streaming, "ConfigurableSpeechProvider", _Provider)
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
