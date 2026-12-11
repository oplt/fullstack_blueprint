"""Current schema preserves analysis checkpoints across forward upgrades."""

import asyncio
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.modules.identity.models import User
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.repository import MeetingsRepository
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from alembic import command


@pytest.mark.asyncio
@pytest.mark.parametrize("migrated_db", ["0001"], indirect=True)
async def test_checkpoint_migration_preserves_existing_runs(migrated_db):
    config, _database = migrated_db
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    user_id = uuid4().hex
    try:
        async with sessions() as db:
            db.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
            await db.flush()
            meeting = Meeting(user_id=user_id, title="Preserve", summary="Existing minutes")
            db.add(meeting)
            await db.flush()
            run = await MeetingsRepository(db).create_analysis_run(
                meeting_id=meeting.id,
                transcript_id="t",
                transcript_version=1,
                transcript_digest="d",
                analysis_key="migration",
                status="completed",
                stage="completed",
                checkpoint_json={"old": {"summary": "cached"}},
            )
            await db.commit()
            run_id, meeting_id = run.id, meeting.id
        await asyncio.to_thread(command.upgrade, config, "head")
        await asyncio.to_thread(command.check, config)
        async with sessions() as db:
            repo = MeetingsRepository(db)
            run = await repo.get_analysis_run(run_id)
            assert run.status == "completed"
            assert run.checkpoint_json == {"old": {"summary": "cached"}}
            assert (await repo.get_meeting_unscoped(meeting_id)).summary == "Existing minutes"
    finally:
        await engine.dispose()
