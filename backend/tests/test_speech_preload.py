"""Optional local speech model load must prefer the cache and stay optional."""

from typing import ClassVar

import pytest

from backend.modules.speech import provider
from backend.modules.speech.provider import _load_whisper


class FakeWhisperModel:
    calls: ClassVar[list[bool]] = []

    def __init__(self, model: str, **kwargs):
        self.model = model
        self.local_files_only = kwargs.get("local_files_only")
        FakeWhisperModel.calls.append(self.local_files_only)


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch):
    FakeWhisperModel.calls = []
    _load_whisper.cache_clear()
    monkeypatch.setattr("faster_whisper.WhisperModel", FakeWhisperModel)
    yield
    _load_whisper.cache_clear()


def test_local_files_only_uses_cache_without_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider.settings, "STT_LOCAL_FILES_ONLY", True)
    model = _load_whisper("small", "cpu", "int8", 1)
    assert isinstance(model, FakeWhisperModel)
    assert FakeWhisperModel.calls == [True]


def test_cached_local_model_is_preferred_before_download(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider.settings, "STT_LOCAL_FILES_ONLY", False)
    monkeypatch.setattr("faster_whisper.WhisperModel", FakeWhisperModel)

    def _raise_local(model, **kwargs):
        if kwargs.get("local_files_only") is True:
            raise FileNotFoundError("missing cache")
        return FakeWhisperModel(model, **kwargs)

    monkeypatch.setattr("faster_whisper.WhisperModel", _raise_local)
    model = _load_whisper("small", "cpu", "int8", 2)
    assert isinstance(model, FakeWhisperModel)
    assert FakeWhisperModel.calls == [False]


def test_local_files_only_propagates_missing_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider.settings, "STT_LOCAL_FILES_ONLY", True)

    def _raise_local(model, **kwargs):  # noqa: ARG001 - signature must match WhisperModel
        raise FileNotFoundError("missing cache")

    monkeypatch.setattr("faster_whisper.WhisperModel", _raise_local)
    with pytest.raises(FileNotFoundError):
        _load_whisper("small", "cpu", "int8", 3)
