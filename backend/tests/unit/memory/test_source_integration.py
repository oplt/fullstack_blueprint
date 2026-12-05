"""Explicit source-kind dispatch for meeting, messaging and assistant ingestion."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.ai.streaming import AiStreamService
from backend.modules.meetings.service import MeetingsService
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.domain import MemorySource
from backend.modules.memory.extraction import ExtractionContext, MemoryExtractor
from backend.modules.memory.sources import (
    MemorySourceRepository,
    build_meeting_memory_content,
    content_revision,
)
from backend.modules.messaging.worker import _queue_messaging_memory
from backend.tests.unit.memory.test_service_flow import _config


def _meeting_repo(*scalars):
    repo = object.__new__(MemorySourceRepository)
    repo.db = SimpleNamespace(scalar=AsyncMock(side_effect=scalars))
    return repo


def _messaging_repo(*scalars):
    repo = object.__new__(MemorySourceRepository)
    repo.db = SimpleNamespace(scalar=AsyncMock(side_effect=scalars))
    return repo


@pytest.mark.asyncio
async def test_owned_run_requires_exact_project_context() -> None:
    run = SimpleNamespace(
        id="run-1", agent_id="agent-1", variables_json={"project_id": "project-1"}
    )
    repo = object.__new__(MemorySourceRepository)
    repo.db = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: run))
    )
    assert (
        await repo.owned_run(
            user_id="owner", run_id="run-1", agent_id="agent-1", project_id="project-1"
        )
        is run
    )
    assert (
        await repo.owned_run(user_id="owner", run_id="run-1", agent_id="agent-1", project_id=None)
        is None
    )
    run.variables_json = {}
    assert (
        await repo.owned_run(
            user_id="owner", run_id="run-1", agent_id="agent-1", project_id="project-1"
        )
        is None
    )


@pytest.mark.asyncio
async def test_meeting_source_returns_only_confirmed_item() -> None:
    meeting = SimpleNamespace(
        id="meeting-1",
        user_id="owner",
        project_id="project-1",
        recording_id="recording-1",
        deleted_at=None,
        metadata_json={"recording_consent": {"acknowledged": True}},
    )
    decision = SimpleNamespace(
        id="decision-1",
        title="Adopt PostgreSQL",
        rationale="Operational simplicity",
        transcript_version=4,
    )
    repo = _meeting_repo(meeting, 4, decision)

    source = await repo.resolve_source(
        user_id="owner",
        message_id="meeting-1",
        project_id="project-1",
        run_id=None,
        source_kind="meeting",
        source_item_id="decision-1",
        expected_text=build_meeting_memory_content(
            meeting_id="meeting-1", transcript_version=4, decision=decision
        ),
    )

    assert source is not None
    assert "Confirmed decision [decision-1]: Adopt PostgreSQL" in source["content"]
    assert "Operational simplicity" in source["content"]
    assert "Full transcript" not in source["content"]
    assert source["source_message_id"] == "meeting-1"
    assert source["source_item_id"] == "decision-1"
    assert source["source_ref"] == "meeting:meeting-1:transcript:4:decision:decision-1"
    assert source["kind"] == "meeting"
    assert source["revision"] == content_revision(source["content"])


@pytest.mark.asyncio
async def test_meeting_source_rejects_proposed_or_stale_items() -> None:
    meeting = SimpleNamespace(
        id="meeting-1",
        user_id="owner",
        project_id="project-1",
        recording_id="recording-1",
        deleted_at=None,
        metadata_json={"recording_consent": {"acknowledged": True}},
    )
    repo = _meeting_repo(meeting, 4, None, None)

    source = await repo.resolve_source(
        user_id="owner",
        message_id="meeting-1",
        project_id="project-1",
        run_id=None,
        source_kind="meeting",
        source_item_id="decision-1",
    )

    assert source is None


@pytest.mark.asyncio
async def test_messaging_source_requires_owner_scoped_link() -> None:
    job = SimpleNamespace(
        id="job-1",
        direction="inbound",
        link_id="link-1",
        project_id="project-1",
        text="I prefer concise replies.",
    )
    repo = _messaging_repo(job, None)

    source = await repo.resolve_source(
        user_id="owner",
        message_id="job-1",
        project_id="project-1",
        run_id=None,
        source_kind="messaging",
    )

    assert source is None
    link_query = repo.db.scalar.await_args_list[1].args[0]
    assert "owner" in str(link_query.compile(compile_kwargs={"literal_binds": True}))


@pytest.mark.asyncio
async def test_messaging_source_uses_owned_job_without_phone_identity() -> None:
    job = SimpleNamespace(
        id="job-1",
        direction="inbound",
        link_id="link-1",
        project_id="project-1",
        text="I prefer concise replies.",
    )
    link = SimpleNamespace(id="link-1", user_id="owner", address="+15555550100")
    repo = _messaging_repo(job, link)

    source = await repo.resolve_source(
        user_id="owner",
        message_id="job-1",
        project_id="project-1",
        run_id=None,
        source_kind="messaging",
    )

    assert source is not None
    assert source["kind"] == "messaging"
    assert source["source_ref"] == "messaging:job-1"
    assert source["content"] == "I prefer concise replies."
    assert "phone" not in source
    assert link.address not in source["quote"]


@pytest.mark.asyncio
async def test_meeting_source_rejects_project_mismatch() -> None:
    meeting = SimpleNamespace(
        id="meeting-1",
        user_id="owner",
        project_id="project-1",
        recording_id="recording-1",
        deleted_at=None,
        metadata_json={"recording_consent": {"acknowledged": True}},
    )
    repo = _meeting_repo(meeting)

    source = await repo.resolve_source(
        user_id="owner",
        message_id="meeting-1",
        project_id="project-other",
        run_id=None,
        source_kind="meeting",
        source_item_id="decision-1",
    )

    assert source is None


@pytest.mark.asyncio
async def test_mcp_source_is_deferred_and_never_trusted() -> None:
    repo = object.__new__(MemorySourceRepository)
    repo.db = SimpleNamespace(scalar=AsyncMock())

    source = await repo.resolve_source(
        user_id="owner",
        message_id="tool-output-1",
        project_id=None,
        run_id=None,
        source_kind="mcp",
    )

    assert source is None
    repo.db.scalar.assert_not_awaited()


@pytest.mark.asyncio
async def test_meeting_queue_stages_confirmed_owner_items_only(monkeypatch) -> None:
    queue = AsyncMock()
    monkeypatch.setattr(
        MemoryConfig,
        "from_settings",
        lambda: SimpleNamespace(enabled=True, write_enabled=True, mem0_configured=True),
    )
    monkeypatch.setattr("backend.modules.memory.jobs.queue_turn_memory_extraction", queue)
    service = object.__new__(MeetingsService)
    service.transcript = AsyncMock(return_value={"transcript_version": 3})
    meeting = SimpleNamespace(
        id="meeting-1",
        user_id="owner",
        organization_id=None,
        project_id="project-1",
        metadata_json={"recording_consent": {"acknowledged": True}},
    )
    confirmed = SimpleNamespace(
        id="decision-ok",
        status="confirmed",
        transcript_version=3,
        title="Adopt PostgreSQL",
        rationale=None,
    )
    proposed = SimpleNamespace(id="decision-no", status="proposed", transcript_version=3)
    stale = SimpleNamespace(id="decision-stale", status="confirmed", transcript_version=2)
    owner_action = SimpleNamespace(
        id="action-ok",
        status="approved",
        approved_by="owner",
        assignee_id="owner",
        transcript_version=3,
        title="Write migration",
        description=None,
        due_date=None,
    )
    other_action = SimpleNamespace(
        id="action-other",
        status="approved",
        approved_by="owner",
        assignee_id="other",
        transcript_version=3,
    )

    await service.queue_meeting_memory(
        meeting, [confirmed, proposed, stale], [owner_action, other_action]
    )

    assert queue.await_count == 2
    calls = [call.kwargs for call in queue.await_args_list]
    assert {call["source_item_id"] for call in calls} == {"decision-ok", "action-ok"}
    assert all(call["source_kind"] == "meeting" for call in calls)
    assert all(call["project_id"] == "project-1" for call in calls)
    assert all(call["source_message_id"] == "meeting-1" for call in calls)
    assert all("user_message" not in call and "assistant_message" not in call for call in calls)


@pytest.mark.asyncio
async def test_meeting_queue_skips_without_recording_consent(monkeypatch) -> None:
    queue = AsyncMock()
    monkeypatch.setattr(
        MemoryConfig,
        "from_settings",
        lambda: SimpleNamespace(enabled=True, write_enabled=True, mem0_configured=True),
    )
    monkeypatch.setattr("backend.modules.memory.jobs.queue_turn_memory_extraction", queue)
    service = object.__new__(MeetingsService)
    service.transcript = AsyncMock()
    meeting = SimpleNamespace(
        id="meeting-1",
        user_id="owner",
        organization_id=None,
        project_id="project-1",
        metadata_json={},
    )

    await service.queue_meeting_memory(
        meeting,
        [SimpleNamespace(id="d", status="confirmed", transcript_version=1)],
    )

    queue.assert_not_awaited()
    service.transcript.assert_not_awaited()


@pytest.mark.asyncio
async def test_messaging_queue_uses_committed_job_identity(monkeypatch) -> None:
    queue = AsyncMock()
    monkeypatch.setattr(
        MemoryConfig,
        "from_settings",
        lambda: SimpleNamespace(enabled=True, write_enabled=True, mem0_configured=True),
    )
    monkeypatch.setattr("backend.modules.memory.jobs.queue_turn_memory_extraction", queue)
    job = SimpleNamespace(id="job-1", project_id="project-1", text="I prefer concise replies.")

    await _queue_messaging_memory("owner", job)

    kwargs = queue.await_args.kwargs
    assert kwargs["source_kind"] == "messaging"
    assert kwargs["source_message_id"] == "job-1"
    assert kwargs["project_id"] == "project-1"
    assert kwargs["agent_id"] == "messaging"
    assert kwargs["source_revision"] == content_revision(job.text)


@pytest.mark.asyncio
async def test_assistant_queue_uses_persisted_user_message_id(monkeypatch) -> None:
    queue = AsyncMock()
    monkeypatch.setattr(
        MemoryConfig,
        "from_settings",
        lambda: SimpleNamespace(enabled=True, write_enabled=True, mem0_configured=True),
    )
    monkeypatch.setattr("backend.modules.memory.jobs.queue_turn_memory_extraction", queue)

    await AiStreamService._queue_assistant_memory_extraction(
        None,
        user_id="owner",
        agent_id="assistant",
        run_id="run-1",
        project_id="project-1",
        source_message_id="message-1",
        source_content="I prefer concise replies.",
    )

    kwargs = queue.await_args.kwargs
    assert kwargs["source_kind"] == "chat"
    assert kwargs["source_message_id"] == "message-1"
    assert kwargs["project_id"] == "project-1"


@pytest.mark.asyncio
async def test_meeting_extraction_uses_meeting_prompt() -> None:
    requests: list = []

    class _Gateway:
        async def generate(self, request):
            requests.append(request)
            return AiProviderResponse(
                provider_key="fake", model="test", output_json={"memories": []}
            )

    extractor = MemoryExtractor(gateway=_Gateway(), config=_config())
    await extractor._generate(
        user_text="Confirmed decision [d]: Adopt PostgreSQL.",
        context=ExtractionContext(
            user_id="owner",
            agent_id="meeting",
            project_id="project-1",
            source=MemorySource.MEETING,
        ),
    )

    prompt = requests[0].messages[0].content
    assert "meeting transcript" in prompt.lower()
    assert "Do not convert every participant statement" in prompt
