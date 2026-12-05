"""P0-04: readiness and the worker validate the exact prompt they execute."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.config import settings
from backend.modules.ai.models import AiPromptTemplate, AiPromptVersion
from backend.modules.messaging import readiness, worker
from backend.modules.messaging.models import MessagingJob, now
from backend.tests.factories.messaging import seed_account

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


async def seed_prompt(db, user_id, *, versions, active):
    template = AiPromptTemplate(
        id="messaging-template",
        user_id=user_id,
        key="messaging",
        name="Messaging",
        active_version_id=None,
    )
    db.add(template)
    await db.flush()
    defaults = {
        "provider_key": "openai_compatible",
        "model_name": "local-model",
        "system_prompt": "Be concise.",
        "user_prompt_template": "{{user_message}}",
        "response_format": "text",
        "is_published": True,
    }
    for number, (version_id, overrides) in enumerate(versions.items(), start=1):
        db.add(
            AiPromptVersion(
                id=version_id,
                prompt_template_id=template.id,
                version_number=number,
                **{**defaults, **overrides},
            )
        )
    await db.flush()
    template.active_version_id = active
    await db.commit()
    return template


def inbound_job(link, *, prompt_version_id=None, text="question"):
    return MessagingJob(
        id="job",
        link_id=link.id,
        installation_id=link.installation_id,
        installation_scope=link.installation_scope,
        installation_generation=link.generation,
        binding_epoch=link.binding_epoch,
        recipient_address=link.address,
        provider=link.provider,
        event_key="event",
        direction="inbound",
        text=text,
        status="pending",
        prompt_version_id=prompt_version_id,
        deadline_at=now() + timedelta(hours=1),
        next_attempt_at=now(),
    )


def configure_generation(monkeypatch):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(worker, "endpoint_is_local", lambda _url: True)
    monkeypatch.setattr(worker, "ensure_text_allowed", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        worker,
        "PlatformConfigService",
        lambda _db: SimpleNamespace(ensure_module_enabled=AsyncMock()),
    )


async def test_pinned_version_must_still_be_active(messaging_db):
    db, _sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_prompt(
        db,
        link.user_id,
        versions={
            "version-old": {},
            "version-new": {},
        },
        active="version-new",
    )

    assert await readiness.messaging_prompt(db, link.user_id, version_id="version-old") is None
    assert (
        await readiness.messaging_prompt_snapshot(db, link.user_id, version_id="version-old")
        is None
    )
    snapshot = await readiness.messaging_prompt_snapshot(db, link.user_id, version_id="version-new")
    assert snapshot is not None
    assert snapshot.version_id == "version-new"


@pytest.mark.parametrize(
    "overrides",
    [
        {"is_published": False},
        {"provider_key": "openai"},
        {"response_format": "json_object"},
        {"system_prompt": "The user wrote {{user_message}}"},
        {"user_prompt_template": "No placeholder"},
    ],
)
async def test_invalid_active_prompt_is_not_executed(messaging_db, overrides):
    db, _sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_prompt(
        db,
        link.user_id,
        versions={"version-1": overrides},
        active="version-1",
    )

    assert await readiness.messaging_prompt_snapshot(db, link.user_id) is None


async def test_worker_fails_stale_pin_without_running_inference(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_prompt(
        db,
        link.user_id,
        versions={"version-old": {}, "version-new": {}},
        active="version-new",
    )
    db.add(inbound_job(link, prompt_version_id="version-old"))
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    configure_generation(monkeypatch)
    inference = AsyncMock()
    monkeypatch.setattr(
        worker, "AiRunService", lambda _db: SimpleNamespace(run_resolved_prompt=inference)
    )

    claim = await worker.claim()
    assert claim is not None
    assert await worker.generate(*claim) is False

    fresh = await db.get(MessagingJob, "job", populate_existing=True)
    assert fresh.status == "failed"
    assert fresh.error == "local_prompt_missing"
    inference.assert_not_awaited()


async def test_worker_executes_validated_snapshot_not_a_second_lookup(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_prompt(db, link.user_id, versions={"version-1": {}}, active="version-1")
    db.add(inbound_job(link))
    await db.commit()
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    configure_generation(monkeypatch)
    run = SimpleNamespace(id="run-1", output_text="answer", prompt_version_id="version-1")
    inference = AsyncMock(return_value=run)
    monkeypatch.setattr(
        worker, "AiRunService", lambda _db: SimpleNamespace(run_resolved_prompt=inference)
    )

    claim = await worker.claim()
    assert claim is not None
    assert await worker.generate(*claim) is True

    snapshot = inference.await_args.args[0]
    assert snapshot.version_id == "version-1"
    assert snapshot.user_id == link.user_id
    fresh = await db.get(MessagingJob, "job", populate_existing=True)
    assert fresh.status == "ready_to_send"
    assert fresh.reply == "answer"
    assert fresh.prompt_version_id == "version-1"


async def test_readiness_and_worker_reject_the_same_invalid_placeholder(messaging_db, monkeypatch):
    db, sessions = messaging_db
    link, _ = await seed_account(db)
    await seed_prompt(
        db,
        link.user_id,
        versions={"version-1": {"user_prompt_template": "No placeholder"}},
        active="version-1",
    )
    db.add(inbound_job(link))
    await db.commit()

    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "AI_COMPATIBLE_BASE_URL", "http://127.0.0.1:8000/v1")
    monkeypatch.setattr(readiness, "external_delivery_allowed", lambda: True)
    monkeypatch.setattr(
        readiness,
        "PlatformConfigService",
        lambda _db: SimpleNamespace(
            get_platform_metadata=AsyncMock(return_value=SimpleNamespace(enabled_modules=["ai"]))
        ),
    )
    assert "user_message_placeholder_required_in_user_role_only" in await readiness.readiness(
        db, link.user_id
    )

    monkeypatch.setattr(worker, "SessionLocal", sessions)
    configure_generation(monkeypatch)
    inference = AsyncMock()
    monkeypatch.setattr(
        worker, "AiRunService", lambda _db: SimpleNamespace(run_resolved_prompt=inference)
    )
    claim = await worker.claim()
    assert claim is not None
    assert await worker.generate(*claim) is False
    inference.assert_not_awaited()
    fresh = await db.get(MessagingJob, "job", populate_existing=True)
    assert fresh.error == "local_prompt_missing"
