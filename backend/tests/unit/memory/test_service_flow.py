"""Service-level tests for the semantic memory flow (no database required)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from backend.core.processing_policy import PolicyViolation, ProcessingPolicy, use_policy
from backend.modules.ai.contracts import AiProviderRequest, AiProviderResponse
from backend.modules.memory import service as service_module
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.consolidation import MemoryConsolidator
from backend.modules.memory.domain import (
    MemoryCandidate,
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemorySearchRequest,
    MemoryType,
)
from backend.modules.memory.extraction import ExtractionOutcome, MemoryExtractor
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.models import MemoryRegistry
from backend.modules.memory.policies import MemoryPolicyService
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.retrieval import MemoryContextBuilder
from backend.modules.memory.service import MemoryService
from fastapi import HTTPException


class _FakeGateway:
    def __init__(self, payload: dict):
        self.payload = payload

    async def generate(self, request: AiProviderRequest) -> AiProviderResponse:  # noqa: ARG002
        return AiProviderResponse(
            provider_key="fake",
            model="test-model",
            output_json=self.payload,
        )


class _FakeMem0:
    def __init__(self, *, existing: list[MemoryItem] | None = None):
        self.existing = existing or []
        self.added: list[dict] = []
        self.get_all_calls: list[dict] = []
        self.search_calls: list[dict] = []

    async def search(self, **kwargs):
        self.search_calls.append(kwargs)
        return list(self.existing)

    async def get(self, memory_id):
        return next((record for record in self.existing if record.id == memory_id), None)

    async def add(self, **kwargs):
        self.added.append(kwargs)
        return {"id": f"memory-{len(self.added)}"}

    async def get_all(self, **kwargs):
        self.get_all_calls.append(kwargs)
        return list(self.existing)

    async def delete(self, memory_id: str) -> None:  # noqa: ARG002
        return None


def _config(**overrides: object) -> MemoryConfig:
    base = replace(
        MemoryConfig.from_settings(),
        enabled=True,
        write_enabled=True,
        audit_enabled=False,
        min_confidence=0.65,
        extraction_enabled=True,
        extraction_fallback_enabled=False,
        consolidation_enabled=False,
        entity_extraction_enabled=True,
    )
    return replace(base, **overrides)


def _registry_row(*, memory_id: str = "existing-1", status: str = "active"):
    return SimpleNamespace(
        id=f"registry-{memory_id}",
        external_memory_id=memory_id,
        user_id="user-1",
        project_id=None,
        memory_level="user",
        agent_id="default",
        run_id=None,
        scope=None,
        expires_at=None,
        status=status,
        version=1,
        supersedes_external_id=None,
        memory_type="preference",
        confidence=0.9,
        consent_status="implicit",
    )


@pytest.mark.asyncio
async def test_forget_older_version_deletes_active_successor(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    old = _registry_row(memory_id="old", status="corrected")
    current = _registry_row(memory_id="current")
    current.version = 2
    current.supersedes_external_id = "old"
    rows = {row.external_memory_id: row for row in (old, current)}
    service.registry_repo.get_by_external_id = AsyncMock(side_effect=rows.get)
    service.registry_repo.get_successor = AsyncMock(
        side_effect=lambda memory_id: current if memory_id == "old" else None
    )
    service.registry_repo.mark_deleted = AsyncMock()
    provider.delete = AsyncMock()

    await service.forget(user_id="user-1", memory_id="old", reason="user_deleted")

    assert {call.args[0] for call in provider.delete.await_args_list} == {"old", "current"}
    assert {call.args[0] for call in service.registry_repo.mark_delete_pending.await_args_list} == {
        "old",
        "current",
    }


@pytest.mark.asyncio
async def test_history_from_older_version_includes_active_successor(monkeypatch):
    service, _ = _service(monkeypatch, payload={})
    old = _registry_row(memory_id="old", status="corrected")
    current = _registry_row(memory_id="current")
    current.version = 2
    current.supersedes_external_id = "old"
    rows = {row.external_memory_id: row for row in (old, current)}
    service.registry_repo.get_by_external_id = AsyncMock(side_effect=rows.get)
    service.registry_repo.get_successor = AsyncMock(
        side_effect=lambda memory_id: current if memory_id == "old" else None
    )
    monkeypatch.setattr(
        "backend.modules.memory.management.MemoryManagement.record",
        AsyncMock(side_effect=lambda row: row),
    )

    versions = await service.get_memory_versions(user_id="user-1", memory_id="old")

    assert versions == [current, old]


def test_tombstone_redacts_content_metadata():
    row = MemoryRegistry(
        external_memory_id="remote",
        memory_level="user",
        provenance_json='{"evidence": [{"quote": "private fact"}]}',
        entities_json='["Private person"]',
        proposal_content="private fact",
        content_hash="secret-hash",
    )

    row.redact_content_metadata()

    assert row.provenance_json is None
    assert row.entities_json == "[]"
    assert row.proposal_content is None
    assert row.content_hash is None


def _service(
    monkeypatch: pytest.MonkeyPatch,
    *,
    payload: dict,
    config: MemoryConfig | None = None,
    mem0: _FakeMem0 | None = None,
    existing_rows: list | None = None,
) -> tuple[MemoryService, _FakeMem0]:
    resolved_config = config or _config()
    service = object.__new__(MemoryService)
    service.config = resolved_config
    empty_result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
    service.db = SimpleNamespace(commit=AsyncMock(), execute=AsyncMock(return_value=empty_result))
    service.policy = MemoryPolicyService(resolved_config.min_confidence)
    service.extractor = MemoryExtractor(gateway=_FakeGateway(payload), config=resolved_config)
    service.consolidator = MemoryConsolidator(dedup_threshold=resolved_config.dedup_threshold)
    service.ranker = MemoryRanker()
    service.context_builder = MemoryContextBuilder(service, config=resolved_config)
    fake_mem0 = mem0 or _FakeMem0()
    service.mem0 = fake_mem0
    service.registry_repo = SimpleNamespace(
        quarantine=AsyncMock(),
        find_active_by_content_hash=AsyncMock(return_value=None),
        get_active_by_external_ids=AsyncMock(return_value=existing_rows or []),
        register=AsyncMock(),
        mark_superseded=AsyncMock(),
        mark_delete_pending=AsyncMock(),
        get_successor=AsyncMock(return_value=None),
    )
    service.audit_repo = SimpleNamespace(log_operation=AsyncMock())

    async def resolve_source(**kwargs):
        return [
            {
                "source_message_id": kwargs["message_id"],
                "quote": kwargs["expected_text"],
                "origin": "user",
                "kind": "chat",
                "revision": "test-source-revision",
            }
        ]

    service.source_repo = SimpleNamespace(resolve_chat=AsyncMock(side_effect=resolve_source))
    service.project_access = SimpleNamespace(
        filter_accessible_project_ids=AsyncMock(return_value=set()),
        get_project_for_user=AsyncMock(return_value=object()),
    )
    monkeypatch.setattr(service_module, "invalidate_memory_search_cache", AsyncMock())
    return service, fake_mem0


def _preference_payload(content: str, *, confidence: float = 0.9) -> dict:
    return {
        "memories": [
            {
                "content": content,
                "memory_type": "preference",
                "confidence": confidence,
                "importance": 0.8,
            }
        ]
    }


@pytest.mark.asyncio
async def test_process_turn_persists_validated_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload=_preference_payload("The user prefers FastAPI examples."),
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert len(results) == 1
    assert results[0].accepted is True
    assert mem0.added == []
    registered = service.registry_repo.register.await_args.kwargs
    assert registered["content_hash"]
    assert registered["status"] == "pending_confirmation"
    assert registered["user_id"] == "user-1"


@pytest.mark.asyncio
async def test_extracted_validity_and_provenance_reach_registry_and_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_from = datetime.now(UTC) - timedelta(days=1)
    expires_at = datetime.now(UTC) + timedelta(days=2)
    service, mem0 = _service(
        monkeypatch,
        payload={
            "memories": [
                {
                    "content": "The user prefers FastAPI examples.",
                    "memory_type": "preference",
                    "confidence": 0.9,
                    "valid_from": valid_from.isoformat(),
                    "expires_at": expires_at.isoformat(),
                }
            ]
        },
    )

    await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    registered = service.registry_repo.register.await_args.kwargs
    assert registered["expires_at"] == expires_at
    assert registered["provenance"]["valid_from"] == valid_from.isoformat()
    assert registered["provenance"]["source_message_ids"] == ["message-1"]
    assert registered["valid_from"] == valid_from
    assert mem0.added == []


def test_provider_metadata_extra_cannot_override_owner() -> None:
    meta = MemoryMetadata(
        memory_level=MemoryLevel.USER,
        memory_type=MemoryType.PREFERENCE,
        user_id="user-1",
        agent_id="default",
        extra={"user_id": "forged-user"},
    )
    with pytest.raises(ValueError, match="metadata"):
        meta.to_dict()


@pytest.mark.asyncio
async def test_model_outage_does_not_complete_turn_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    service.extractor.extract_with_metadata = AsyncMock(
        return_value=ExtractionOutcome(candidates=[], failure_reason="model_unavailable")
    )

    with pytest.raises(RuntimeError, match="model_unavailable"):
        await service.process_turn_memories(
            user_id="user-1",
            agent_id="default",
            run_id="run-1",
            project_id=None,
            user_message="I prefer FastAPI.",
            assistant_message="Noted.",
            source_message_id="message-1",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", ["consent", "secret", "project", "policy"])
async def test_extraction_preflight_blocks_model_call(
    monkeypatch: pytest.MonkeyPatch, blocked: str
) -> None:
    config = _config(consent_required=blocked == "consent")
    service, _ = _service(monkeypatch, payload={"memories": []}, config=config)
    service.extractor.extract_with_metadata = AsyncMock()
    if blocked == "project":
        service.project_access.get_project_for_user.return_value = None
    kwargs = {
        "user_id": "user-1",
        "agent_id": "default",
        "run_id": "run-1",
        "project_id": "project-1" if blocked == "project" else None,
        "user_message": "password: secret123" if blocked == "secret" else "I prefer FastAPI.",
        "assistant_message": "Noted.",
        "source_message_id": "message-1",
    }

    if blocked == "policy":
        with use_policy(ProcessingPolicy.LOCAL_ONLY), pytest.raises(PolicyViolation):
            await service.process_turn_memories(**kwargs)
    elif blocked == "project":
        with pytest.raises(HTTPException):
            await service.process_turn_memories(**kwargs)
    else:
        assert await service.process_turn_memories(**kwargs) == []

    service.extractor.extract_with_metadata.assert_not_awaited()


@pytest.mark.asyncio
async def test_registry_and_audit_commit_together(monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _service(
        monkeypatch,
        payload=_preference_payload("The user prefers FastAPI examples."),
        config=_config(audit_enabled=True),
    )

    await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    service.audit_repo.log_operation.assert_awaited_once()
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_pending_preference_does_not_supersede_active_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = MemoryItem(
        id="existing-1",
        content="The user prefers Flask.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
            confidence=0.8,
        ),
    )
    service, mem0 = _service(
        monkeypatch,
        payload=_preference_payload("The user now prefers FastAPI."),
        config=_config(consolidation_enabled=True),
        mem0=_FakeMem0(existing=[existing]),
        existing_rows=[_registry_row()],
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I now prefer FastAPI.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results[0].accepted is True
    assert mem0.added == []
    assert mem0.get_all_calls == []
    service.registry_repo.mark_superseded.assert_not_awaited()


@pytest.mark.asyncio
async def test_active_consolidation_searches_authorized_scope_and_preserves_conflict(monkeypatch):
    old = MemoryItem(
        id="existing-1",
        content="The user prefers Flask.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )
    new = "The user prefers FastAPI."
    service, mem0 = _service(
        monkeypatch,
        payload={},
        config=_config(consolidation_enabled=True),
        mem0=_FakeMem0(existing=[old]),
        existing_rows=[_registry_row()],
    )

    def fact(value, quote):
        return {
            "subject": "user",
            "predicate": "web_framework",
            "value": value,
            "qualifiers": [],
            "quote": quote,
        }

    service.extractor._gateway = _FakeGateway(
        {
            "assessments": [
                {
                    "existing_id": "existing-1",
                    "relation": "contradicts",
                    "candidate": fact("FastAPI", new),
                    "existing": fact("Flask", old.content),
                }
            ]
        }
    )
    result = await service._persist_candidate(
        MemoryCandidate(content=new, memory_type=MemoryType.PREFERENCE, confidence=0.9),
        user_id="user-1",
        agent_id="default",
        run_id=None,
        project_id=None,
        source_message_id="message-1",
    )
    assert result.accepted
    assert mem0.get_all_calls == []
    assert mem0.search_calls[0]["query"] == new
    assert mem0.search_calls[0]["user_id"] == "user-1"
    relations = service.registry_repo.register.await_args.kwargs["provenance"]["consolidation"]
    assert relations[0]["relation"] == "contradicts"
    assert relations[0]["existing_id"] == "existing-1"
    service.registry_repo.mark_superseded.assert_not_awaited()


@pytest.mark.asyncio
async def test_identical_event_is_not_dropped_by_registry_hash(monkeypatch):
    service, mem0 = _service(monkeypatch, payload={})
    service.registry_repo.find_active_by_content_hash.return_value = _registry_row()
    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user completed onboarding.",
        memory_level="episodic",
        memory_type="event",
    )
    assert result.accepted
    assert len(mem0.added) == 1


@pytest.mark.asyncio
async def test_lexical_candidate_absent_from_vector_results_is_semantically_compared(monkeypatch):
    old = MemoryItem(
        id="existing-1",
        content="The user prefers brief answers.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )
    new = "The user likes short responses."
    service, mem0 = _service(
        monkeypatch,
        payload={},
        config=_config(consolidation_enabled=True),
        mem0=_FakeMem0(existing=[old]),
        existing_rows=[_registry_row()],
    )
    mem0.search = AsyncMock(return_value=[])
    index_result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: ["existing-1"]))
    service.db.execute.return_value = index_result
    identity = {"subject": "user", "predicate": "answer_length", "value": "brief", "qualifiers": []}
    service.extractor._gateway = _FakeGateway(
        {
            "assessments": [
                {
                    "existing_id": "existing-1",
                    "relation": "equivalent",
                    "candidate": {**identity, "quote": new},
                    "existing": {**identity, "quote": old.content},
                }
            ]
        }
    )
    result = await service._persist_candidate(
        MemoryCandidate(content=new, memory_type=MemoryType.PREFERENCE, confidence=0.9),
        user_id="user-1",
        agent_id="default",
        run_id=None,
        project_id=None,
        source_message_id="message-1",
    )
    assert result.memory_id == "existing-1"
    assert mem0.added == []


@pytest.mark.asyncio
async def test_recall_restores_conflict_flags_after_registry_hydration(monkeypatch):
    old = MemoryItem(
        id="old",
        content="The user prefers brief answers.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )
    new = MemoryItem(
        id="new",
        content="The user prefers detailed answers.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )
    old_row, new_row = _registry_row(memory_id="old"), _registry_row(memory_id="new")
    new_row.provenance_json = json.dumps(
        {
            "consolidation": [
                {"relation": "contradicts", "existing_id": "old"},
            ]
        }
    )
    service, mem0 = _service(monkeypatch, payload={}, existing_rows=[old_row, new_row])
    mem0.available = True
    mem0.search = AsyncMock(return_value=[old, new])
    results = await service.recall(
        MemorySearchRequest(
            user_id="user-1",
            agent_id="default",
            query="answer style",
            memory_levels=[MemoryLevel.USER],
        )
    )
    by_id = {item.id: item for item in results}
    assert by_id["old"].metadata.provenance["conflicts_with"] == ["new"]
    assert by_id["new"].metadata.provenance["conflicts_with"] == ["old"]


@pytest.mark.asyncio
async def test_pending_memory_is_hidden_while_active_memory_remains_readable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    active = MemoryItem(
        id="existing-1",
        content="The user prefers Flask.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )
    pending = MemoryItem(
        id="pending-1",
        content="The user prefers FastAPI.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[_registry_row()])

    visible = await service._filter_authorized_read_items("user-1", [active, pending])

    assert [item.id for item in visible] == ["existing-1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("level", "row_overrides", "requested"),
    [
        (MemoryLevel.AGENT, {"agent_id": "other-agent"}, {"agent_id": "default"}),
        (MemoryLevel.SESSION, {"run_id": "other-run"}, {"run_id": "run-1"}),
        (MemoryLevel.PROJECT, {"project_id": "other-project"}, {"project_id": "project-1"}),
    ],
)
async def test_registry_scope_must_match_requested_scope(
    monkeypatch: pytest.MonkeyPatch,
    level: MemoryLevel,
    row_overrides: dict,
    requested: dict,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    item = MemoryItem(
        id="existing-1",
        content="Scoped content",
        metadata=MemoryMetadata(
            memory_level=level,
            memory_type=MemoryType.SEMANTIC,
            user_id="user-1",
            agent_id="default",
        ),
    )
    row = _registry_row()
    row.memory_level = level.value
    for key, value in row_overrides.items():
        setattr(row, key, value)
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[row])
    service.project_access.filter_accessible_project_ids.return_value = {"other-project"}

    visible = await service._filter_authorized_read_items(
        "user-1", [item], levels=[level], **requested
    )

    assert visible == []


@pytest.mark.asyncio
async def test_registry_hydrates_metadata_and_rejects_provider_content_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    content = "The user prefers FastAPI."
    item = MemoryItem(
        id="existing-1",
        content=content,
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.EVENT,
            user_id="forged-user",
            agent_id="forged-agent",
        ),
    )
    row = _registry_row()
    row.content_hash = memory_content_hash(content)
    row.provenance_json = json.dumps({"source": "chat", "valid_from": "2026-01-01T00:00:00+00:00"})
    row.valid_from = datetime(2026, 1, 1, tzinfo=UTC)
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[row])

    visible = await service._filter_authorized_read_items("user-1", [item])
    assert visible[0].metadata.user_id == "user-1"
    assert visible[0].metadata.memory_type == MemoryType.PREFERENCE
    assert visible[0].metadata.valid_from == datetime(2026, 1, 1, tzinfo=UTC)

    item.content = "Provider changed the content."
    assert await service._filter_authorized_read_items("user-1", [item]) == []


@pytest.mark.asyncio
async def test_read_respects_current_consent_and_validity(monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _service(
        monkeypatch, payload={"memories": []}, config=_config(consent_required=True)
    )
    item = MemoryItem(
        id="existing-1",
        content="The user prefers FastAPI.",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )
    row = _registry_row()
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[row])

    assert await service._filter_authorized_read_items("user-1", [item]) == []
    row.consent_status = "explicit"
    row.valid_from = datetime.now(UTC) + timedelta(days=1)
    assert await service._filter_authorized_read_items("user-1", [item]) == []
    row.valid_from = datetime.now(UTC) - timedelta(days=1)
    assert [
        record.id for record in await service._filter_authorized_read_items("user-1", [item])
    ] == ["existing-1"]


@pytest.mark.asyncio
async def test_partial_provider_search_keeps_successful_level(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(
        monkeypatch,
        payload={"memories": []},
        existing_rows=[_registry_row(memory_id="memory-1")],
    )
    service.mem0.available = True
    item = MemoryItem(
        id="memory-1",
        content="FastAPI preference",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )

    async def search(**kwargs):
        if kwargs["memory_level"] == MemoryLevel.AGENT:
            raise RuntimeError("provider timeout")
        return [item]

    service.mem0.search = search
    request = MemorySearchRequest(user_id="user-1", agent_id="default", query="FastAPI")

    request.memory_levels = [MemoryLevel.USER, MemoryLevel.AGENT]
    result = await service.search(request)
    assert [record.id for record in result.items] == ["memory-1"]
    assert result.status == "partial"


@pytest.mark.asyncio
async def test_unavailable_provider_is_not_reported_as_empty_search(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    service.mem0.available = False
    request = MemorySearchRequest(user_id="user-1", agent_id="default", query="FastAPI")

    with pytest.raises(HTTPException) as error:
        await service.recall(request)

    assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_process_turn_skips_duplicate_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload=_preference_payload("The user prefers FastAPI examples."),
    )
    service.registry_repo.find_active_by_content_hash.return_value = SimpleNamespace(
        external_memory_id="existing-1"
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI examples.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results[0].accepted is True
    assert results[0].status == "pending_confirmation"
    assert service.registry_repo.register.await_args.kwargs["status"] == "pending_confirmation"
    assert mem0.added == []


@pytest.mark.asyncio
async def test_assistant_hallucination_is_rejected_by_confidence_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload={
            "memories": [
                {
                    "content": "The user is a senior engineer.",
                    "memory_type": "semantic",
                    "confidence": 0.9,
                    "importance": 0.9,
                }
            ]
        },
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="What do you think I do?",
        assistant_message="You are a senior engineer.",
        source_message_id="message-1",
    )

    assert results[0].accepted is False
    assert mem0.added == []


@pytest.mark.asyncio
async def test_forget_all_marks_every_active_memory_deleted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _mem0 = _service(monkeypatch, payload={"memories": []})
    service.registry_repo.list_for_user = AsyncMock(
        return_value=[
            SimpleNamespace(external_memory_id="memory-1", status="active"),
            SimpleNamespace(external_memory_id="memory-2", status="active"),
        ]
    )
    service.registry_repo.mark_deleted = AsyncMock()

    deleted = await service.forget_all(user_id="user-1", reason="user_deleted_all")

    assert deleted == 2
    assert service.registry_repo.mark_deleted.await_count == 2
    assert service.db.commit.await_count == 3


@pytest.mark.asyncio
async def test_failed_forget_remains_retryable_and_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    service.registry_repo.get_by_external_id = AsyncMock(return_value=_registry_row())
    service.registry_repo.mark_deleted = AsyncMock()
    service.mem0.delete = AsyncMock(side_effect=RuntimeError("provider down"))

    with pytest.raises(HTTPException) as error:
        await service.forget(user_id="user-1", memory_id="existing-1", reason="user_deleted")

    assert error.value.status_code == 503
    service.registry_repo.mark_delete_pending.assert_awaited_once_with("existing-1")
    service.registry_repo.mark_deleted.assert_not_awaited()
    service.db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_delete_all_keeps_remote_object_retryable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    service.registry_repo.list_for_user = AsyncMock(
        return_value=[SimpleNamespace(external_memory_id="memory-1", status="active")]
    )
    service.registry_repo.mark_deleted = AsyncMock()
    service.mem0.delete = AsyncMock(side_effect=RuntimeError("provider down"))

    deleted = await service.forget_all(user_id="user-1", reason="user_deleted_all")

    assert deleted == 0
    service.registry_repo.mark_delete_pending.assert_awaited_once_with("memory-1")
    service.registry_repo.mark_deleted.assert_not_awaited()


@pytest.mark.asyncio
async def test_correction_retains_old_provider_content_for_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    service.registry_repo.get_by_external_id = AsyncMock(return_value=_registry_row())
    service.db.scalar = AsyncMock(return_value=_registry_row())
    service.registry_repo.mark_corrected = AsyncMock()
    service.registry_repo.mark_deleted = AsyncMock()
    service.mem0.delete = AsyncMock()

    result = await service.correct(
        user_id="user-1",
        memory_id="existing-1",
        content="The user prefers FastAPI.",
        reason="updated preference",
    )

    assert result.accepted is True
    service.registry_repo.mark_corrected.assert_awaited_once_with("existing-1", result.memory_id)
    service.registry_repo.mark_deleted.assert_not_awaited()
    service.mem0.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_correction_preserves_privacy_expiry_and_increments_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(monkeypatch, payload={"memories": []})
    original = _registry_row()
    original.privacy = "sensitive"
    original.version = 3
    original.valid_from = datetime(2026, 1, 1, tzinfo=UTC)
    original.expires_at = datetime.now(UTC) + timedelta(days=2)
    service.registry_repo.get_by_external_id = AsyncMock(return_value=original)
    service.db.scalar = AsyncMock(return_value=original)
    service.registry_repo.mark_corrected = AsyncMock()
    service.registry_repo.mark_deleted = AsyncMock()

    result = await service.correct(
        user_id="user-1",
        memory_id="existing-1",
        content="The user prefers FastAPI.",
        reason="updated preference",
    )

    assert result.accepted
    written = mem0.added[0]["metadata"]
    assert written["privacy"] == "sensitive"
    assert written["version"] == 4
    assert written["valid_from"] == original.valid_from.isoformat()
    assert written["expires_at"] <= original.expires_at.isoformat()
    registered = service.registry_repo.register.await_args.kwargs
    assert registered["version"] == 4
    assert registered["supersedes_external_id"] == "existing-1"
    assert registered["privacy"] == "sensitive"
    assert registered["expires_at"] <= original.expires_at


@pytest.mark.asyncio
async def test_public_metadata_cannot_inject_nested_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(monkeypatch, payload={"memories": []})

    with pytest.raises(ValueError, match="Arbitrary memory metadata"):
        await service.remember(
            user_id="user-1",
            agent_id="default",
            content="The user prefers FastAPI.",
            memory_level="user",
            metadata={"provenance": {"source_message_ids": ["forged"]}},
        )

    assert mem0.added == []


def test_prompt_context_uses_source_label_without_private_reference() -> None:
    item = MemoryItem(
        id="memory-1",
        content="The user prefers FastAPI.",
        registry_id="registry-memory-1",
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
            source_ref="private-message-reference",
        ),
    )

    context = MemoryContextBuilder(memory_service=object()).format_context_block([item])

    assert '"source":"chat"' in context
    assert "private-message-reference" not in context


@pytest.mark.asyncio
async def test_project_candidate_without_project_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(
        monkeypatch,
        payload={
            "memories": [
                {
                    "content": "The project uses PostgreSQL for persistence.",
                    "memory_type": "decision",
                    "confidence": 0.9,
                    "importance": 0.9,
                }
            ]
        },
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="We decided to use PostgreSQL.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results[0].accepted is False
    assert results[0].rejection_reason == "project_scope_required"
    assert mem0.added == []
