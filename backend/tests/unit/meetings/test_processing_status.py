"""Meeting detail reflects durable speech and analysis state."""

from types import SimpleNamespace

import pytest
from backend.core.config import settings
from backend.modules.meetings.service import MeetingsService


@pytest.mark.parametrize(
    ("recording_status", "error_code", "version", "run_status", "run_version", "stage"),
    [
        ("queued", None, 0, None, 0, "queued"),
        ("transcribing", None, 0, None, 0, "transcribing"),
        ("failed", "no_speech", 0, None, 0, "no_speech"),
        ("completed", None, 1, None, 0, "transcript_ready"),
        ("completed", None, 1, "running", 1, "analyzing"),
        ("completed", None, 1, "completed", 1, "completed"),
        ("completed", None, 1, "failed", 1, "failed"),
        ("completed", None, 2, "completed", 1, "transcript_ready"),
    ],
)
def test_processing_status(  # noqa: PLR0913, PLR0917 - explicit parametrized cases
    monkeypatch, recording_status, error_code, version, run_status, run_version, stage
):
    monkeypatch.setattr(settings, "MEETING_ANALYSIS_ENABLED", True)
    monkeypatch.setattr(settings, "MEETING_ANALYSIS_AUTO_START", True)
    meeting = SimpleNamespace(status="ready")
    recording = SimpleNamespace(
        status=recording_status, error_code=error_code, transcript_version=version
    )
    job = SimpleNamespace(id="job-1")
    run = (
        SimpleNamespace(id="run-1", status=run_status, transcript_version=run_version)
        if run_status
        else None
    )

    processing = MeetingsService._processing_status(meeting, recording, job, run)

    assert processing.stage == stage
    assert processing.speech_job_id == "job-1"
    assert processing.analysis_run_id == ("run-1" if run else None)
    assert processing.transcript_available == (version > 0)
    assert processing.analysis_expected == (version > 0 and run_version != version)
