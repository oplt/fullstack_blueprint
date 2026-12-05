"""Service-level tests for the semantic memory flow (no database required)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from backend.core.processing_policy import PolicyViolation, ProcessingPolicy, use_policy
from backend.modules.ai.contracts import AiProviderRequest, AiProviderResponse
from backend.modules.ai.errors import AiProviderError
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
    MemoryWriteResult,
    PermanentExtractionError,
)
from backend.modules.memory.extraction import ExtractionOutcome, MemoryExtractor
from backend.modules.memory.governance import memory_content_hash
from backend.modules.memory.models import MemoryRegistry
from backend.modules.memory.policies import MemoryPolicyService
from backend.modules.memory.ranking import MemoryRanker
from backend.modules.memory.retrieval import MemoryContextBuilder
from backend.modules.memory.review import MemoryReview
from backend.modules.memory.service import MemoryService
from backend.modules.memory.vector_store import NativeMemoryProvider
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
        self.available = True
        self.instance_id = "test-instance"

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
    now = datetime.now(UTC)
    return MemoryRegistry(
        id=f"registry-{memory_id}",
        external_memory_id=memory_id,
        provider_instance_id="test-instance",
        user_id="user-1",
        project_id=None,
        memory_level="user",
        agent_id="default",
        run_id=None,
        scope=None,
        memory_type="preference",
        confidence=0.9,
        consent_status="implicit",
        retention_policy="default",
        expires_at=None,
        valid_from=None,
        privacy="normal",
        version=1,
        supersedes_external_id=None,
        occurred_at=None,
        last_confirmed_at=None,
        importance=0.5,
        entities_json="[]",
        proposal_content=None,
        approved_from_version=None,
        review_expires_at=None,
        content_hash=None,
        provenance_json=None,
        conflict_status="unreviewed",
        corrected_by_external_id=None,
        status=status,
        created_at=now,
        updated_at=now,
        deleted_at=None,
        purge_after=None,
        purge_attempts=0,
    )


@pytest.mark.asyncio
async def test_forget_tombstones_whole_chain_before_provider_io(monkeypatch):
    service, provider = _service(monkeypatch, payload={})
    monkeypatch.setattr("backend.modules.memory.service.MemoryCandidateIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.MemoryEntityIndex.remove", AsyncMock())
    old = _registry_row(memory_id="old", status="corrected")
    current = _registry_row(memory_id="current")
    current.version = 2
    current.supersedes_external_id = "old"
    rows = {row.external_memory_id: row for row in (old, current)}
    service.registry_repo.get_by_external_id = AsyncMock(side_effect=rows.get)
    service.registry_repo.get_successor = AsyncMock(
        side_effect=lambda memory_id: current if memory_id == "old" else None
    )
    service.db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: [old, current]))
    provider.delete = AsyncMock()

    await service.forget(user_id="user-1", memory_id="old", reason="user_deleted")

    assert old.status == current.status == "delete_pending"
    assert old.provenance_json is None and current.provenance_json is None
    provider.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_version_chain_traversal_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _service(monkeypatch, payload={})
    first = _registry_row(memory_id="v0")
    successors = []
    for number in range(1, 101):
        row = _registry_row(memory_id=f"v{number}")
        row.version = number + 1
        row.supersedes_external_id = f"v{number - 1}"
        successors.append(row)
    service.registry_repo.get_successor = AsyncMock(side_effect=successors)

    with pytest.raises(HTTPException) as error:
        await service._latest_version(first)

    assert error.value.status_code == 409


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
    service.db = SimpleNamespace(
        commit=AsyncMock(),
        rollback=AsyncMock(),
        execute=AsyncMock(return_value=empty_result),
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [])),
        get=AsyncMock(return_value=None),
        delete=AsyncMock(),
    )
    service.policy = MemoryPolicyService(resolved_config.min_confidence)
    service.extractor = MemoryExtractor(gateway=_FakeGateway(payload), config=resolved_config)
    service.consolidator = MemoryConsolidator(dedup_threshold=resolved_config.dedup_threshold)
    service.ranker = MemoryRanker()
    service.context_builder = MemoryContextBuilder(service, config=resolved_config)
    fake_mem0 = mem0 or _FakeMem0()
    service.mem0 = fake_mem0

    def _register(**kwargs):
        return SimpleNamespace(
            id=kwargs.get("registry_id") or f"registry-{kwargs['external_memory_id']}",
            external_memory_id=kwargs["external_memory_id"],
            status=kwargs["status"],
        )

    service.registry_repo = SimpleNamespace(
        quarantine=AsyncMock(),
        find_active_by_content_hash=AsyncMock(return_value=None),
        find_active_duplicates=AsyncMock(return_value=[]),
        get_active_by_external_ids=AsyncMock(return_value=existing_rows or []),
        register=AsyncMock(side_effect=_register),
        mark_superseded=AsyncMock(),
        mark_delete_pending=AsyncMock(),
        get_successor=AsyncMock(return_value=None),
        get_by_registry_id=AsyncMock(return_value=None),
        list_for_user_batch=AsyncMock(return_value=[]),
        enqueue_purge_target=AsyncMock(),
        lock_exact_duplicate_scope=AsyncMock(),
        lock_chain=AsyncMock(),
    )
    service.audit_repo = SimpleNamespace(log_operation=AsyncMock())

    async def resolve_chat(**kwargs):
        return [
            {
                "source_message_id": kwargs["message_id"],
                "quote": kwargs["expected_text"],
                "origin": "user",
                "kind": "chat",
                "revision": "test-source-revision",
            }
        ]

    async def resolve_source(**kwargs):
        return {
            "content": "",
            "source_message_id": kwargs["message_id"],
            "kind": "chat",
            "revision": "test-source-revision",
            "quote": "",
        }

    async def owned_run(**kwargs):
        return SimpleNamespace(
            id=kwargs["run_id"],
            agent_id=kwargs["agent_id"],
            variables_json={"project_id": kwargs.get("project_id")},
        )

    service.source_repo = SimpleNamespace(
        resolve_chat=AsyncMock(side_effect=resolve_chat),
        resolve_source=AsyncMock(side_effect=resolve_source),
        owned_run=AsyncMock(side_effect=owned_run),
    )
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
@pytest.mark.parametrize(
    ("reason", "error"),
    [
        ("model_unavailable", RuntimeError),
        ("invalid_output", RuntimeError),
        ("local_provider", PermanentExtractionError),
        ("provider_rejected", PermanentExtractionError),
    ],
)
async def test_failed_turn_extraction_does_not_complete(
    monkeypatch: pytest.MonkeyPatch, reason: str, error: type[Exception]
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    service.extractor.extract_with_metadata = AsyncMock(
        return_value=ExtractionOutcome(candidates=[], failure_reason=reason)
    )

    with pytest.raises(error, match=reason):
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
@pytest.mark.parametrize(
    ("operation", "error", "reason"),
    [
        ("prepare_embedding", AiProviderError("configuration"), "embedding_rejected"),
        ("prepare_embedding", AiProviderError("busy", retryable=True), "embedding_unavailable"),
        ("persist", ConnectionError(), "native_write_failed"),
    ],
)
async def test_native_write_failure_classification(monkeypatch, operation, error, reason):
    service, _ = _service(monkeypatch, payload={}, config=_config(provider="postgres"))
    native = MagicMock(spec=NativeMemoryProvider)
    native.prepare_embedding.return_value = [1.0]
    native.instance_id = "postgres:test"
    getattr(native, operation).side_effect = error
    service.mem0 = native

    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
    )

    assert not result.accepted
    assert result.rejection_reason == reason
    service.db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome",
    [
        ExtractionOutcome(candidates=[]),
        ExtractionOutcome(candidates=[], failure_reason="extraction_disabled"),
    ],
)
async def test_successful_empty_or_intentionally_disabled_extraction_is_terminal(
    monkeypatch: pytest.MonkeyPatch, outcome: ExtractionOutcome
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    service.extractor.extract_with_metadata = AsyncMock(return_value=outcome)

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results == []


@pytest.mark.asyncio
async def test_extraction_disabled_without_fallback_is_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(
        monkeypatch,
        payload={"memories": []},
        config=_config(extraction_enabled=False, extraction_fallback_enabled=False),
    )

    results = await service.process_turn_memories(
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id=None,
        user_message="I prefer FastAPI.",
        assistant_message="Noted.",
        source_message_id="message-1",
    )

    assert results == []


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
async def test_exact_dedup_does_not_reuse_implicit_for_explicit_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(monkeypatch, payload={})
    implicit = _registry_row(memory_id="implicit")
    implicit.consent_status = "implicit"
    implicit.provenance_json = json.dumps({"requested_expires_at": None})
    service.registry_repo.find_active_duplicates = AsyncMock(return_value=[implicit])

    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
        consent_status="explicit",
    )

    assert result.accepted
    assert result.registry_id != implicit.id
    assert service.registry_repo.register.await_args.kwargs["consent_status"] == "explicit"
    assert len(mem0.added) == 1


@pytest.mark.asyncio
async def test_exact_dedup_ignores_wrong_provider_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(monkeypatch, payload={})
    foreign = _registry_row(memory_id="foreign")
    foreign.provider_instance_id = "other-instance"
    foreign.provenance_json = json.dumps({"requested_expires_at": None})
    service.registry_repo.find_active_duplicates = AsyncMock(return_value=[foreign])

    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
    )

    assert result.accepted
    assert result.registry_id != foreign.id
    assert len(mem0.added) == 1


@pytest.mark.asyncio
async def test_exact_dedup_preserves_case_for_case_sensitive_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(monkeypatch, payload={})
    case_only_match = _registry_row(memory_id="lowercase-id")
    case_only_match.proposal_content = "the user uses id-9472"
    case_only_match.provenance_json = json.dumps({"requested_expires_at": None})
    service.registry_repo.find_active_duplicates = AsyncMock(return_value=[case_only_match])

    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user uses ID-9472",
        memory_level="user",
        memory_type="preference",
    )

    assert result.accepted
    assert result.registry_id != case_only_match.id
    assert len(mem0.added) == 1


@pytest.mark.asyncio
async def test_exact_dedup_selects_matching_temporal_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mem0 = _service(monkeypatch, payload={})
    wrong = _registry_row(memory_id="wrong-expiry")
    wrong.proposal_content = "The user prefers FastAPI."
    wrong.provenance_json = json.dumps({"requested_expires_at": "2030-01-01T00:00:00+00:00"})
    right = _registry_row(memory_id="right-expiry")
    right.proposal_content = "The user prefers FastAPI."
    right.provenance_json = json.dumps({"requested_expires_at": None})
    service.registry_repo.find_active_duplicates = AsyncMock(return_value=[wrong, right])

    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
    )

    assert result.accepted is True
    assert result.memory_id == "right-expiry"
    assert result.registry_id == right.id
    assert mem0.added == []


@pytest.mark.asyncio
async def test_exact_dedup_uses_canonical_user_scope_without_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    service.registry_repo.find_active_duplicates = AsyncMock(return_value=[])

    await service.remember(
        user_id="user-1",
        agent_id="another-agent",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
    )

    assert service.registry_repo.find_active_duplicates.await_args.kwargs["agent_id"] is None


@pytest.mark.asyncio
async def test_exact_dedup_uses_agent_scope_for_agent_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    service.registry_repo.find_active_duplicates = AsyncMock(return_value=[])

    await service.remember(
        user_id="user-1",
        agent_id="agent-a",
        content="Use concise answers.",
        memory_level="agent",
        memory_type="instruction",
    )

    assert service.registry_repo.find_active_duplicates.await_args.kwargs["agent_id"] == "agent-a"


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
async def test_search_rejects_unowned_session_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    service.mem0.available = True
    service.source_repo.owned_run = AsyncMock(return_value=None)
    request = MemorySearchRequest(
        user_id="user-1",
        agent_id="default",
        query="FastAPI",
        run_id="run-other",
        memory_levels=[MemoryLevel.SESSION],
    )

    with pytest.raises(HTTPException) as error:
        await service.search(request)

    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_search_audit_commit_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []}, config=_config(audit_enabled=True))
    service.mem0.available = True
    service.mem0.search = AsyncMock(return_value=[])
    request = MemorySearchRequest(user_id="user-1", agent_id="default", query="FastAPI")

    await service.search(request, audit_commit=False)
    service.db.commit.assert_not_awaited()

    await service.search(request, audit_commit=True)
    service.db.commit.assert_awaited_once()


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
    monkeypatch.setattr("backend.modules.memory.service.MemoryCandidateIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.MemoryEntityIndex.remove", AsyncMock())
    rows = [_registry_row(memory_id="memory-1"), _registry_row(memory_id="memory-2")]
    service.registry_repo.list_for_user_batch = AsyncMock(side_effect=[rows, []])
    service.db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: rows))

    deleted = await service.forget_all(user_id="user-1", reason="user_deleted_all")

    assert deleted == 2
    assert {row.status for row in rows} == {"delete_pending"}
    assert service.db.commit.await_count >= 1


@pytest.mark.asyncio
async def test_forget_native_row_uses_local_cleanup_not_current_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, provider = _service(monkeypatch, payload={})
    monkeypatch.setattr("backend.modules.memory.service.MemoryCandidateIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.MemoryEntityIndex.remove", AsyncMock())
    native_delete = AsyncMock()
    monkeypatch.setattr("backend.modules.memory.service.delete_native_registry_rows", native_delete)
    row = _registry_row(memory_id="native:native-1")
    service.registry_repo.get_by_external_id = AsyncMock(return_value=row)
    service.db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: [row]))
    provider.delete = AsyncMock()

    await service.forget(user_id="user-1", memory_id="native:native-1", reason="user_deleted")

    assert row.status == "delete_pending"
    native_delete.assert_awaited_once_with(service.db, row.id)
    provider.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_forget_imported_native_queues_original_provider_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, provider = _service(monkeypatch, payload={})
    monkeypatch.setattr("backend.modules.memory.service.MemoryCandidateIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.MemoryEntityIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.delete_native_registry_rows", AsyncMock())
    row = _registry_row(memory_id="native:imported")
    mapping = SimpleNamespace(
        original_external_id="mem0-original",
        original_provider_id="old-instance",
        purge_on_delete=True,
    )
    service.registry_repo.get_by_external_id = AsyncMock(return_value=row)
    service.db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: [row]))
    service.db.get = AsyncMock(return_value=mapping)
    provider.delete = AsyncMock()

    await service.forget(user_id="user-1", memory_id="native:imported", reason="user_deleted")

    service.registry_repo.enqueue_purge_target.assert_awaited_once_with(
        external_memory_id="mem0-original", provider_instance_id="old-instance"
    )
    service.db.delete.assert_awaited_once_with(mapping)
    provider.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_forget_audit_does_not_store_raw_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []}, config=_config(audit_enabled=True))
    row = _registry_row()
    service.registry_repo.get_by_external_id = AsyncMock(return_value=row)
    service.db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: [row]))
    monkeypatch.setattr("backend.modules.memory.service.MemoryCandidateIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.MemoryEntityIndex.remove", AsyncMock())

    await service.forget(
        user_id="user-1",
        memory_id="existing-1",
        reason="sensitive free-text reason",
    )

    metadata = service.audit_repo.log_operation.await_args.kwargs["metadata"]
    assert metadata == {"reason_provided": True, "versions": 1}
    assert "sensitive free-text reason" not in str(metadata)


@pytest.mark.asyncio
async def test_failed_remote_forget_stays_hidden_and_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, provider = _service(monkeypatch, payload={"memories": []})
    monkeypatch.setattr("backend.modules.memory.service.MemoryCandidateIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.MemoryEntityIndex.remove", AsyncMock())
    row = _registry_row()
    service.registry_repo.get_by_external_id = AsyncMock(return_value=row)
    service.db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: [row]))
    provider.delete = AsyncMock(side_effect=RuntimeError("provider down"))

    await service.forget(user_id="user-1", memory_id="existing-1", reason="user_deleted")

    assert row.status == "delete_pending"
    provider.delete.assert_not_awaited()
    service.db.commit.assert_awaited()


@pytest.mark.asyncio
async def test_delete_all_tombstones_rows_before_remote_purge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, provider = _service(monkeypatch, payload={"memories": []})
    monkeypatch.setattr("backend.modules.memory.service.MemoryCandidateIndex.remove", AsyncMock())
    monkeypatch.setattr("backend.modules.memory.service.MemoryEntityIndex.remove", AsyncMock())
    row = _registry_row(memory_id="memory-1")
    service.registry_repo.list_for_user_batch = AsyncMock(side_effect=[[row], []])
    service.db.scalars = AsyncMock(return_value=SimpleNamespace(all=lambda: [row]))
    provider.delete = AsyncMock(side_effect=RuntimeError("provider down"))

    deleted = await service.forget_all(user_id="user-1", reason="user_deleted_all")

    assert deleted == 1
    assert row.status == "delete_pending"
    provider.delete.assert_not_awaited()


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
    saved = service.registry_repo.register.await_args.kwargs
    assert saved["provenance"]["verification"] == "manual_claim"
    assert saved["provenance"]["evidence_origin"] == "prior_version"
    service.registry_repo.mark_corrected.assert_awaited_once_with(
        "existing-1", result.memory_id, expected_version=1
    )
    service.registry_repo.mark_deleted.assert_not_awaited()
    service.mem0.delete.assert_not_awaited()


@pytest.mark.asyncio
async def test_correction_rejects_expired_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    original = _registry_row()
    original.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    service.registry_repo.get_by_external_id = AsyncMock(return_value=original)
    service.db.scalar = AsyncMock(return_value=original)

    with pytest.raises(HTTPException) as error:
        await service.correct(
            user_id="user-1",
            memory_id="existing-1",
            content="The user prefers FastAPI.",
            reason="expired",
        )

    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_correction_fails_closed_when_successor_transition_loses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    original = _registry_row()
    service.registry_repo.get_by_external_id = AsyncMock(return_value=original)
    service.db.scalar = AsyncMock(return_value=original)
    service.registry_repo.mark_corrected = AsyncMock(return_value=None)

    with pytest.raises(HTTPException) as error:
        await service.correct(
            user_id="user-1",
            memory_id="existing-1",
            content="The user prefers FastAPI.",
            reason="updated preference",
        )

    assert error.value.status_code == 409
    service.db.rollback.assert_awaited()


@pytest.mark.asyncio
async def test_correction_recomputes_entities_and_does_not_store_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(
        monkeypatch,
        payload={"memories": []},
        config=_config(audit_enabled=True),
    )
    original = _registry_row()
    original.entities_json = '["OldEntity"]'
    service.registry_repo.get_by_external_id = AsyncMock(return_value=original)
    service.db.scalar = AsyncMock(return_value=original)
    service.registry_repo.mark_corrected = AsyncMock(return_value=original)

    await service.correct(
        user_id="user-1",
        memory_id="existing-1",
        content="The user builds APIs with FastAPI and PostgreSQL.",
        reason="sensitive free-text reason",
    )

    saved = service.registry_repo.register.await_args.kwargs
    assert "OldEntity" not in saved["entities"]
    assert saved["provenance"]["correction_reason_provided"] is True
    assert "correction_reason" not in saved["provenance"]
    audit_metadata = service.audit_repo.log_operation.await_args.kwargs["metadata"]
    assert audit_metadata == {
        "replacement_id": service.registry_repo.register.await_args.kwargs["external_memory_id"],
        "reason_provided": True,
    }
    assert "sensitive free-text reason" not in str(saved["provenance"])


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


@pytest.mark.asyncio
async def test_rejected_proposal_replay_is_terminal_and_not_recreated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, provider = _service(monkeypatch, payload={})

    def existing_rejected(**kwargs):
        return SimpleNamespace(
            id=kwargs["registry_id"],
            external_memory_id=kwargs["external_memory_id"],
            status="rejected",
        )

    service.registry_repo.register = AsyncMock(side_effect=existing_rejected)

    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
        source_ref="message-1",
        status="pending_confirmation",
    )

    assert result.accepted is False
    assert result.rejection_reason == "proposal_rejected"
    assert provider.added == []


@pytest.mark.asyncio
async def test_confirmed_proposal_replay_returns_existing_active_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, provider = _service(monkeypatch, payload={})

    def existing_active(**kwargs):
        return SimpleNamespace(
            id=kwargs["registry_id"],
            external_memory_id="native:confirmed",
            status="active",
        )

    service.registry_repo.register = AsyncMock(side_effect=existing_active)

    result = await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
        source_ref="message-1",
        status="pending_confirmation",
    )

    assert result.accepted is True
    assert result.memory_id == "native:confirmed"
    assert result.status == "active"
    assert provider.added == []


@pytest.mark.asyncio
async def test_proposal_identity_is_stable_per_source_and_distinct_across_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})

    async def proposal_id(source_ref: str) -> str:
        await service.remember(
            user_id="user-1",
            agent_id="default",
            content="The user prefers FastAPI.",
            memory_level="user",
            memory_type="preference",
            source_ref=source_ref,
            status="pending_confirmation",
        )
        return service.registry_repo.register.await_args.kwargs["registry_id"]

    first = await proposal_id("message-1")
    replay = await proposal_id("message-1")
    other_source = await proposal_id("message-2")

    assert first == replay
    assert first != other_source


@pytest.mark.asyncio
async def test_exact_dedup_takes_a_scoped_transaction_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})

    await service.remember(
        user_id="user-1",
        agent_id="default",
        content="The user prefers FastAPI.",
        memory_level="user",
        memory_type="preference",
        status="active",
    )

    lock = service.registry_repo.lock_exact_duplicate_scope
    lock.assert_awaited_once()
    kwargs = lock.await_args.kwargs
    assert kwargs["user_id"] == "user-1"
    assert kwargs["memory_level"] == "user"
    assert kwargs["memory_type"] == "preference"
    assert kwargs["project_id"] is None
    assert kwargs["agent_id"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("memory_level", "memory_type"),
    [("session", "semantic"), ("user", "episodic")],
)
async def test_temporal_or_session_writes_do_not_use_exact_dedup_lock(
    monkeypatch: pytest.MonkeyPatch,
    memory_level: str,
    memory_type: str,
) -> None:
    service, _ = _service(monkeypatch, payload={})

    await service.remember(
        user_id="user-1",
        agent_id="default",
        content="A distinct temporal event.",
        memory_level=memory_level,
        memory_type=memory_type,
        run_id="run-1",
        status="active",
    )

    service.registry_repo.lock_exact_duplicate_scope.assert_not_awaited()


@pytest.mark.asyncio
async def test_write_rejects_unowned_session_run(monkeypatch: pytest.MonkeyPatch) -> None:
    service, _ = _service(monkeypatch, payload={})
    service.source_repo.owned_run = AsyncMock(return_value=None)

    with pytest.raises(HTTPException) as error:
        await service.remember(
            user_id="user-1",
            agent_id="default",
            content="A session fact.",
            memory_level="session",
            run_id="run-other",
        )

    assert error.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["user", "agent"])
async def test_write_rejects_project_scope_for_global_levels(
    monkeypatch: pytest.MonkeyPatch, level: str
) -> None:
    service, _ = _service(monkeypatch, payload={})

    with pytest.raises(HTTPException) as error:
        await service.remember(
            user_id="user-1",
            agent_id="default",
            content="A durable fact.",
            memory_level=level,
            project_id="project-1",
        )

    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_project_derived_user_fact_is_staged_as_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})

    result = await service._persist_candidate(
        MemoryCandidate(
            content="The project uses PostgreSQL for persistence.",
            memory_type=MemoryType.SEMANTIC,
            confidence=0.9,
        ),
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id="project-1",
        source_message_id=None,
    )

    assert result.accepted, result.rejection_reason
    saved = service.registry_repo.register.await_args.kwargs
    assert saved["memory_level"] == "project"
    assert saved["project_id"] == "project-1"


@pytest.mark.asyncio
async def test_episodic_candidate_preserves_run_and_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})

    await service._persist_candidate(
        MemoryCandidate(
            content="The project release is planned for Friday.",
            memory_type=MemoryType.EPISODIC,
            confidence=0.9,
        ),
        user_id="user-1",
        agent_id="default",
        run_id="run-1",
        project_id="project-1",
        source_message_id=None,
    )

    saved = service.registry_repo.register.await_args.kwargs
    assert saved["memory_level"] == "episodic"
    assert saved["run_id"] == "run-1"
    assert saved["project_id"] == "project-1"


def _read_item(memory_id: str, content: str = "The user prefers FastAPI.") -> MemoryItem:
    return MemoryItem(
        id=memory_id,
        content=content,
        metadata=MemoryMetadata(
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            user_id="user-1",
            agent_id="default",
        ),
    )


@pytest.mark.asyncio
async def test_read_filter_always_rejects_withdrawn_and_consent_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(
        monkeypatch,
        payload={},
        config=_config(consent_required=True),
    )
    withdrawn = _registry_row(memory_id="withdrawn")
    withdrawn.consent_status = "withdrawn"
    implicit = _registry_row(memory_id="implicit")
    implicit.consent_status = "implicit"
    explicit = _registry_row(memory_id="explicit")
    explicit.consent_status = "explicit"
    service.registry_repo.get_active_by_external_ids = AsyncMock(
        return_value=[withdrawn, implicit, explicit]
    )

    result = await service._filter_authorized_read_items(
        "user-1",
        [
            _read_item("withdrawn"),
            _read_item("implicit"),
            _read_item("explicit"),
        ],
        levels=[MemoryLevel.USER],
    )

    assert [item.id for item in result] == ["explicit"]


@pytest.mark.asyncio
async def test_read_filter_rejects_foreign_provider_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="foreign")
    row.provider_instance_id = "other-instance"
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[row])

    result = await service._filter_authorized_read_items(
        "user-1", [_read_item("foreign")], levels=[MemoryLevel.USER]
    )

    assert result == []
    service.registry_repo.quarantine.assert_not_awaited()


@pytest.mark.asyncio
async def test_read_filter_rejects_unknown_provider_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="unknown")
    row.provider_instance_id = None
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[row])

    result = await service._filter_authorized_read_items(
        "user-1", [_read_item("unknown")], levels=[MemoryLevel.USER]
    )

    assert result == []
    service.registry_repo.quarantine.assert_not_awaited()


@pytest.mark.asyncio
async def test_read_filter_requires_current_provider_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="remote")
    service.mem0.instance_id = None
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[row])

    result = await service._filter_authorized_read_items(
        "user-1", [_read_item("remote")], levels=[MemoryLevel.USER]
    )

    assert result == []


def test_session_and_episodic_scope_require_exact_project_context() -> None:
    row = _registry_row(memory_id="scoped")
    row.agent_id = "agent-1"
    row.run_id = "run-1"
    row.project_id = None
    for level in (MemoryLevel.SESSION, MemoryLevel.EPISODIC):
        assert not MemoryService._matches_requested_scope(
            row,
            level,
            levels=[level],
            agent_id="agent-1",
            run_id="run-1",
            project_id="project-1",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("level", "memory_type"),
    [("user", "event"), ("agent", "decision"), ("user", "task_state")],
)
async def test_write_rejects_intrinsically_mismatched_type_scope(
    monkeypatch: pytest.MonkeyPatch, level: str, memory_type: str
) -> None:
    service, _ = _service(monkeypatch, payload={})
    with pytest.raises(HTTPException) as error:
        await service.remember(
            user_id="user-1",
            agent_id="default",
            content="A scoped fact.",
            memory_level=level,
            memory_type=memory_type,
        )
    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_session_scope_requires_matching_agent_and_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    row = _registry_row(memory_id="session")
    row.memory_level = "session"
    row.agent_id = "other-agent"
    row.run_id = "run-1"
    row.project_id = None
    service.registry_repo.get_active_by_external_ids = AsyncMock(return_value=[row])

    denied = await service._filter_authorized_read_items(
        "user-1",
        [_read_item("session")],
        levels=[MemoryLevel.SESSION],
        agent_id="default",
        run_id="run-1",
    )
    assert denied == []

    row.agent_id = "default"
    allowed = await service._filter_authorized_read_items(
        "user-1",
        [_read_item("session")],
        levels=[MemoryLevel.SESSION],
        agent_id="default",
        run_id="run-1",
    )
    assert [item.id for item in allowed] == ["session"]


@pytest.mark.asyncio
async def test_native_correction_computes_embedding_outside_lock_and_rechecks_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    native = NativeMemoryProvider(service.db, service.config)
    service.mem0 = native
    events: list[str] = []

    original = _registry_row(memory_id="native:1")
    withdrawn = _registry_row(memory_id="native:1")
    withdrawn.consent_status = "withdrawn"

    async def fake_ensure_compatible() -> None:
        events.append("ensure_compatible")

    async def fake_prepare_embedding(_content: str) -> list[float]:
        events.append("prepare_embedding")
        return [0.1, 0.2]

    async def fake_lock_chain(*, user_id: str, root_registry_id: str) -> None:  # noqa: ARG001
        events.append("lock_chain")

    monkeypatch.setattr(native, "ensure_compatible", fake_ensure_compatible)
    monkeypatch.setattr(native, "prepare_embedding", fake_prepare_embedding)
    monkeypatch.setattr(native, "persist", AsyncMock())
    service.registry_repo.get_by_external_id = AsyncMock(return_value=original)
    service.registry_repo.lock_chain = AsyncMock(side_effect=fake_lock_chain)
    service.db.scalar = AsyncMock(return_value=withdrawn)

    with pytest.raises(HTTPException) as error:
        await service.correct(
            user_id="user-1",
            memory_id="native:1",
            content="The user prefers PostgreSQL.",
            reason="consent revoked during embed",
        )

    assert error.value.status_code == 422
    assert events == ["ensure_compatible", "prepare_embedding", "lock_chain"]
    native.persist.assert_not_awaited()


@pytest.mark.asyncio
async def test_correction_rejects_chain_at_length_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={"memories": []})
    original = _registry_row(memory_id="v100")
    original.version = 100
    service.registry_repo.get_by_external_id = AsyncMock(return_value=original)
    service.db.scalar = AsyncMock(return_value=original)

    with pytest.raises(HTTPException) as error:
        await service.correct(
            user_id="user-1",
            memory_id="v100",
            content="The user prefers FastAPI.",
            reason="chain limit",
        )

    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_chain_traversal_rejects_cross_scope_links(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={})
    first = _registry_row(memory_id="v1")
    first.scope = "user"
    bad_next = _registry_row(memory_id="v2")
    bad_next.version = 2
    bad_next.scope = "agent"
    bad_next.supersedes_external_id = "v1"
    service.registry_repo.get_successor = AsyncMock(return_value=bad_next)
    with pytest.raises(HTTPException) as latest_err:
        await service._latest_version(first)
    assert latest_err.value.status_code == 409

    service.registry_repo.get_by_external_id = AsyncMock(return_value=first)
    with pytest.raises(HTTPException) as pred_err:
        await service._version_predecessors(bad_next)
    assert pred_err.value.status_code == 409


@pytest.mark.asyncio
async def test_review_relations_checks_exact_duplicate_when_consolidation_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={}, config=_config(consolidation_enabled=False))
    row = _registry_row(memory_id="proposal:1")
    row.status = "pending_confirmation"
    row.proposal_content = "The user prefers concise answers."
    service._existing_duplicate = AsyncMock(
        return_value=MemoryWriteResult(
            memory_id="existing-1",
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            accepted=True,
        )
    )
    record = _read_item("proposal:1")
    record.content = "The user prefers concise answers."

    decision, provenance = await MemoryReview(service)._relations(row, record)

    assert decision.operation.value == "none"
    assert decision.existing_id == "existing-1"
    assert provenance["consolidation_status"] == "exact_duplicate"


@pytest.mark.asyncio
async def test_review_relations_marks_unknown_on_relation_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch, payload={}, config=_config(consolidation_enabled=True))
    row = _registry_row(memory_id="proposal:1")
    row.status = "pending_confirmation"
    row.proposal_content = "The user prefers concise answers."
    service._existing_duplicate = AsyncMock(return_value=None)
    service._consolidation_candidates = AsyncMock(side_effect=RuntimeError("model down"))
    record = _read_item("proposal:1")
    record.content = "The user prefers concise answers."

    decision, provenance = await MemoryReview(service)._relations(row, record)

    assert decision.operation.value == "add"
    assert decision.reason == "relation_unknown"
    assert provenance["consolidation_status"] == "unknown"
