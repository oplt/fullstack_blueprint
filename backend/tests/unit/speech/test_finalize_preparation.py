"""Speech finalization preparation leaves transaction ownership with its caller."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.service import FinalizationPreparation, SpeechService


def _service(*, assets):
    recording = SimpleNamespace(id="rec-1", mode="meeting", status="recording")
    job = SimpleNamespace(id="job-1", status="pending")
    service = SpeechService.__new__(SpeechService)
    service.db = SimpleNamespace(flush=AsyncMock(), commit=AsyncMock(), rollback=AsyncMock())
    service.repo = SimpleNamespace(
        get_recording_for_update=AsyncMock(return_value=recording),
        list_assets=AsyncMock(return_value=assets),
        transition_recording=AsyncMock(return_value=True),
        get_or_create_job=AsyncMock(return_value=(job, True)),
    )
    return service


@pytest.mark.asyncio
async def test_prepare_creates_durable_job_without_commit_or_dispatch():
    service = _service(assets=[SimpleNamespace(track_id="track-0", sequence=0)])

    prepared = await service.prepare_finalization(recording_id="rec-1", user_id="user-1")

    assert prepared.job_id == "job-1"
    assert prepared.dispatch_due is True
    assert prepared.newly_finalized is True
    assert prepared.job_created is True
    service.db.flush.assert_awaited_once()
    service.db.commit.assert_not_awaited()
    service.db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_assembly_only_with_one_asset_creates_no_job():
    service = _service(assets=[SimpleNamespace(track_id="track-0", sequence=0)])

    prepared = await service.prepare_finalization(
        recording_id="rec-1", user_id="user-1", transcribe=False
    )

    assert prepared.job_id is None
    assert prepared.dispatch_due is False
    service.repo.get_or_create_job.assert_not_awaited()
    service.db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_manifest_raises_422_without_transaction_side_effects():
    service = _service(assets=[])

    with pytest.raises(SpeechError) as error:
        await service.prepare_finalization(recording_id="rec-1", user_id="user-1")

    assert error.value.status_code == 422
    service.repo.transition_recording.assert_not_awaited()
    service.db.commit.assert_not_awaited()
    service.db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_standalone_commit_failure_does_not_dispatch():
    service = _service(assets=[])
    service.prepare_finalization = AsyncMock(
        return_value=FinalizationPreparation("rec-1", "meeting", "job-1", True)
    )
    service.dispatch_finalization = AsyncMock()
    service.db.commit.side_effect = RuntimeError("commit failed")

    with pytest.raises(RuntimeError, match="commit failed"):
        await service.finalize(recording_id="rec-1", user_id="user-1")

    service.db.rollback.assert_awaited_once()
    service.dispatch_finalization.assert_not_awaited()
