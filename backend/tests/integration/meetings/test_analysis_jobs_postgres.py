"""PostgreSQL meeting-analysis run claims, fencing and chunk resume."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.identity.models import User
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.repository import MeetingsRepository
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def _seed(sessions):
    user_id = uuid4().hex
    async with sessions() as db:
        db.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
        await db.flush()
        meeting = Meeting(
            user_id=user_id,
            title="Planning",
            status="processing",
        )
        db.add(meeting)
        await db.commit()
        await db.refresh(meeting)
        return user_id, meeting.id


@pytest.mark.asyncio
async def test_claim_fencing_and_chunk_resume(migrated_db):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _user_id, meeting_id = await _seed(sessions)
        async with sessions() as db:
            repo = MeetingsRepository(db)
            run = await repo.create_analysis_run(
                meeting_id=meeting_id,
                transcript_id="transcript-1",
                transcript_version=1,
                transcript_digest="digest-1",
                analysis_key="key-1",
                status="queued",
                stage="queued",
                completed_chunks=0,
                total_chunks=1,
                prompt_version=1,
                attempts=0,
                fencing_token=0,
            )
            await db.commit()
            run_id = run.id

        async with sessions() as db:
            repo = MeetingsRepository(db)
            claimed = await repo.claim_analysis_run(run_id, lease_seconds=60)
            assert claimed is not None
            first_token = claimed.fencing_token
            await db.commit()

        async with sessions() as db:
            repo = MeetingsRepository(db)
            run = await repo.get_analysis_run(run_id)
            assert run is not None
            run.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await db.commit()
            reclaimed = await repo.claim_analysis_run(run_id, lease_seconds=60)
            assert reclaimed is not None
            assert reclaimed.fencing_token == first_token + 1
            second_token = reclaimed.fencing_token
            await db.commit()

        async with sessions() as db:
            repo = MeetingsRepository(db)
            assert (
                await repo.update_analysis_progress(
                    run_id, fencing_token=first_token, stage="extracting"
                )
                is False
            )
            assert (
                await repo.update_analysis_progress(
                    run_id, fencing_token=second_token, stage="extracting"
                )
                is True
            )
            await repo.save_analysis_chunk(
                run_id=run_id,
                chunk_index=0,
                input_digest="chunk-digest",
                fencing_token=second_token,
                output_json={"summary": "partial"},
                attempts=1,
            )
            await db.commit()

        async with sessions() as db:
            repo = MeetingsRepository(db)
            chunks = await repo.list_completed_analysis_chunks(run_id)
            assert [chunk.chunk_index for chunk in chunks] == [0]
            assert chunks[0].output_json == {"summary": "partial"}
            assert await repo.complete_analysis_run(run_id, fencing_token=first_token) is False
            assert await repo.complete_analysis_run(run_id, fencing_token=second_token) is True
            await db.commit()

        async with sessions() as db:
            run = await MeetingsRepository(db).get_analysis_run(run_id)
            assert run is not None
            assert run.status == "completed"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_expired_lease_cannot_be_revived_or_publish(migrated_db):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _, meeting_id = await _seed(sessions)
        async with sessions() as db:
            repo = MeetingsRepository(db)
            run = await repo.create_analysis_run(
                meeting_id=meeting_id,
                transcript_id="t",
                transcript_version=1,
                transcript_digest="d",
                analysis_key="expiry",
                status="running",
                stage="extracting",
                attempts=1,
                fencing_token=1,
                lease_expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
            await db.commit()
            assert (
                await repo.renew_analysis_lease(run.id, fencing_token=1, lease_seconds=60) is False
            )
            assert not await repo.save_analysis_chunk(
                run_id=run.id,
                chunk_index=0,
                input_digest="stale",
                fencing_token=1,
                output_json={"summary": "stale"},
                attempts=1,
            )
            assert await repo.list_completed_analysis_chunks(run.id) == []
            assert await repo.complete_analysis_run(run.id, fencing_token=1) is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_late_failure_cannot_overwrite_cancellation(migrated_db):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _, meeting_id = await _seed(sessions)
        async with sessions() as db:
            repo = MeetingsRepository(db)
            run = await repo.create_analysis_run(
                meeting_id=meeting_id,
                transcript_id="t",
                transcript_version=1,
                transcript_digest="d",
                analysis_key="cancel",
                status="running",
                stage="extracting",
                attempts=1,
                fencing_token=1,
                lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
            )
            await db.commit()
            assert await repo.cancel_analysis_run(run.id)
            await db.commit()
            assert (
                await repo.fail_analysis_run(
                    run.id, fencing_token=1, error_message="late", retryable=True
                )
                is False
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_checkpoint_keys_merge_and_stale_owner_cannot_write(migrated_db):
    _config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _, meeting_id = await _seed(sessions)
        async with sessions() as db:
            repo = MeetingsRepository(db)
            run = await repo.create_analysis_run(
                meeting_id=meeting_id,
                transcript_id="t",
                transcript_version=1,
                transcript_digest="d",
                analysis_key="checkpoint",
                status="running",
                stage="extracting",
                attempts=1,
                fencing_token=2,
                lease_expires_at=datetime.now(UTC) + timedelta(seconds=60),
            )
            await db.commit()
            assert await repo.save_analysis_checkpoint(
                run.id, fencing_token=2, key="left", value={"summary": "left"}
            )
            assert await repo.save_analysis_checkpoint(
                run.id, fencing_token=2, key="right", value={"summary": "right"}
            )
            assert not await repo.save_analysis_checkpoint(
                run.id, fencing_token=1, key="stale", value={}
            )
            await db.commit()
        async with sessions() as db:
            result = await MeetingsRepository(db).get_analysis_run(run.id)
            assert result.checkpoint_json == {
                "left": {"summary": "left"},
                "right": {"summary": "right"},
            }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("global_limit", [False, True])
async def test_tenant_admission_is_bounded(migrated_db, monkeypatch, global_limit):
    _config, _database = migrated_db
    monkeypatch.setattr(
        settings,
        "MEETING_ANALYSIS_MAX_ACTIVE_RUNS"
        if global_limit
        else "MEETING_ANALYSIS_MAX_ACTIVE_RUNS_PER_TENANT",
        1,
    )
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        _, meeting_id = await _seed(sessions)
        async with sessions() as db:
            repo = MeetingsRepository(db)
            runs = [
                await repo.create_analysis_run(
                    meeting_id=meeting_id,
                    transcript_id="t",
                    transcript_version=1,
                    transcript_digest="d",
                    analysis_key=f"capacity-{index}",
                    status="queued",
                    stage="queued",
                )
                for index in range(2)
            ]
            await db.commit()

        async def claim(run_id):
            async with sessions() as db:
                claimed = await MeetingsRepository(db).claim_analysis_run(run_id, lease_seconds=60)
                await db.commit()
                return claimed is not None

        outcomes = await asyncio.gather(*(claim(run.id) for run in runs))
        assert sum(outcomes) == 1
    finally:
        await engine.dispose()
