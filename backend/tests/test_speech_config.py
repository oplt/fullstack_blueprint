"""Phase 1: local/HTTP speech configuration must resolve independently."""

from __future__ import annotations

import pytest

from backend.core.config import settings
from backend.modules.speech import engine as engine_module
from backend.modules.speech import provider as provider_module
from backend.modules.speech.media import AudioInfo


def test_engine_is_local_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_ENGINE", "faster_whisper")
    monkeypatch.setattr(settings, "STT_PROVIDER", "faster_whisper")
    assert settings.stt_engine == "faster_whisper"


def test_legacy_cloud_provider_selects_http(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_ENGINE", "faster_whisper")
    monkeypatch.setattr(settings, "STT_PROVIDER", "openai")
    monkeypatch.setattr(settings, "__pydantic_fields_set__", {"STT_PROVIDER"})
    assert settings.stt_engine == "http"


def test_explicit_http_engine_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_ENGINE", "http")
    monkeypatch.setattr(settings, "STT_PROVIDER", "faster_whisper")
    assert settings.stt_engine == "http"


def test_local_and_http_models_are_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_LOCAL_MODEL", "small")
    monkeypatch.setattr(settings, "STT_HTTP_MODEL", "gpt-transcribe")
    monkeypatch.setattr(settings, "STT_MODEL", "legacy-model")
    assert settings.stt_http_model == "gpt-transcribe"
    assert settings.STT_LOCAL_MODEL == "small"


def test_http_model_falls_back_to_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_HTTP_MODEL", "")
    monkeypatch.setattr(settings, "STT_MODEL", "legacy-model")
    assert settings.stt_http_model == "legacy-model"


def test_local_worker_count_never_drops_below_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_LOCAL_WORKERS", 0)
    assert provider_module.local_worker_count() == 1


def test_local_provider_limit_matches_worker_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STT_LOCAL_WORKERS", 3)
    assert provider_module.local_worker_count() == 3


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("dictation", 1_800), ("meeting", 7_200)],
)
def test_quota_modes_are_independent(
    monkeypatch: pytest.MonkeyPatch, mode: str, expected: int
) -> None:
    monkeypatch.setattr(settings, "STT_DAILY_AUDIO_SECONDS_PER_USER", 1_800)
    monkeypatch.setattr(settings, "STT_DICTATION_DAILY_AUDIO_SECONDS_PER_USER", 0)
    monkeypatch.setattr(settings, "STT_MEETING_DAILY_AUDIO_SECONDS_PER_USER", 7_200)
    assert settings.stt_daily_audio_limit(mode) == expected


def test_mp3_and_flac_signatures_are_accepted() -> None:
    assert engine_module.audio_format(b"ID3\x04\x00")[0] == "recording.mp3"
    assert engine_module.audio_format(b"\xff\xfb\x90\x00")[0] == "recording.mp3"
    assert engine_module.audio_format(b"fLaC\x00\x00")[0] == "recording.flac"


def test_unknown_container_is_rejected() -> None:
    with pytest.raises(provider_module.SpeechError) as error:
        engine_module.audio_format(b"not-audio")
    assert error.value.status_code == 415


def test_audio_info_exposes_pcm_and_wav() -> None:
    info = AudioInfo(1.0, "pcm_s16le", 1, 16_000, b"RIFF", b"\x00\x00")
    assert info.normalized_audio == b"RIFF"
    assert info.normalized_pcm == b"\x00\x00"
