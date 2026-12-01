"""Run the worker with real transactions and a scripted model boundary."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from backend.core.config import settings
from backend.core.db import session
from backend.core.processing_policy import ProcessingPolicy
from backend.modules.ai import gateway as gateway_module
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.events.models import OutboxEvent
from backend.modules.identity.models import User
from backend.modules.meetings import job_context
from backend.modules.meetings.analysis_prompts import MEETING_ANALYSIS_PROMPT_VERSION
from backend.modules.meetings.jobs import execute_meeting_analysis_job
from backend.modules.meetings.models import Meeting
from backend.modules.meetings.repository import MeetingsRepository
from backend.modules.meetings.service import MeetingsService
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def _seed_run(sessions):
    user_id = uuid4().hex
    async with sessions() as db:
        db.add(User(id=user_id, email=f"{user_id}@example.test", password_hash=user_id))
        await db.flush()
        meeting = Meeting(
            user_id=user_id,
            title="Planning",
            status="processing",
            summary="Previous successful minutes",
        )
        db.add(meeting)
        await db.flush()
        run = await MeetingsRepository(db).create_analysis_run(
            meeting_id=meeting.id,
            transcript_id="transcript",
            transcript_version=1,
            transcript_digest="digest",
            analysis_key="recovery",
            prompt_version=MEETING_ANALYSIS_PROMPT_VERSION,
            status="queued",
            stage="queued",
            attempts=0,
            fencing_token=0,
        )
        await db.commit()
        run_id, meeting_id = run.id, meeting.id
    return run_id, meeting_id


async def _assert_published(db, run_id, meeting_id):
    repo = MeetingsRepository(db)
    assert (await repo.get_analysis_run(run_id)).status == "completed"
    events = list(
        (
            await db.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.event_type == "meetings.analysis.published.v1"
                )
            )
        ).all()
    )
    assert len(events) == 1
    assert events[0].payload_json["payload"] == {"analysis_run_id": run_id}
    assert (await repo.get_meeting_unscoped(meeting_id)).summary == "Verified minutes"


@pytest.mark.asyncio
@pytest.mark.usefixtures("migrated_db")
@pytest.mark.parametrize("failure_kind", ["publication", "privacy", "transcript", "disabled"])
async def test_worker_resumes_checkpoints_after_publication_failure(monkeypatch, failure_kind):
    engine = create_async_engine(make_url(settings.DATABASE_URL))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(session, "SessionLocal", sessions)
    for flag in ("MEETINGS_ENABLED", "MEETING_ANALYSIS_ENABLED", "AI_ENABLED"):
        monkeypatch.setattr(settings, flag, True)
    policy_state = {"policy": ProcessingPolicy.CLOUD_ALLOWED}

    async def resolve_policy(*_args):
        return policy_state["policy"]

    monkeypatch.setattr(job_context, "resolve_for_organization", resolve_policy)
    provider = SimpleNamespace(key="local", base_url=None)
    gateway = SimpleNamespace(
        select=lambda *_args, **_kwargs: (
            provider,
            SimpleNamespace(context_window=32000),
            "scripted",
        ),
        models=SimpleNamespace(
            route=lambda *_args, **_kwargs: SimpleNamespace(
                provider_key="local", model_id="scripted", context_window=32000
            )
        ),
        providers=SimpleNamespace(
            descriptors=lambda: [{"key": "local", "available": True}], get=lambda _key: provider
        ),
        generate=AsyncMock(
            return_value=AiProviderResponse(
                provider_key="local", model="scripted", output_json={"summary": "Verified minutes"}
            )
        ),
    )
    monkeypatch.setattr(gateway_module, "AiModelGateway", lambda: gateway)
    transcript = {
        "transcript_id": "transcript",
        "transcript_version": 1,
        "transcript_digest": "digest",
        "segments": [
            {
                "id": "seg-1",
                "start_ms": 0,
                "end_ms": 100,
                "speaker": "A",
                "text": "Meeting concluded.",
            }
        ],
    }

    async def generate(_request):
        if failure_kind == "privacy":
            policy_state["policy"] = ProcessingPolicy.LOCAL_ONLY
        elif failure_kind == "transcript":
            transcript["transcript_digest"] = "changed"
        elif failure_kind == "disabled":
            monkeypatch.setattr(settings, "AI_ENABLED", False)
        return AiProviderResponse(
            provider_key="local", model="scripted", output_json={"summary": "Verified minutes"}
        )

    gateway.generate.side_effect = generate
    monkeypatch.setattr(MeetingsService, "transcript", AsyncMock(return_value=transcript))
    monkeypatch.setattr(MeetingsService, "index_transcript", AsyncMock())
    publish = MeetingsService.publish_analysis
    calls = 0

    async def fail_once(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1 and failure_kind == "publication":
            raise TimeoutError("private transient failure")
        return await publish(self, *args, **kwargs)

    monkeypatch.setattr(MeetingsService, "publish_analysis", fail_once)
    try:
        run_id, meeting_id = await _seed_run(sessions)
        await execute_meeting_analysis_job(run_id)
        async with sessions() as db:
            repo = MeetingsRepository(db)
            run = await repo.get_analysis_run(run_id)
            assert run.status == ("retry" if failure_kind == "publication" else "failed")
            assert "private" not in run.error_message
            assert run.checkpoint_json
            assert (
                await repo.get_meeting_unscoped(meeting_id)
            ).summary == "Previous successful minutes"
        if failure_kind != "publication":
            return
        assert gateway.generate.await_count == 2
        await execute_meeting_analysis_job(run_id)
        assert gateway.generate.await_count == 2
        async with sessions() as db:
            repo = MeetingsRepository(db)
            await _assert_published(db, run_id, meeting_id)
    finally:
        await engine.dispose()
