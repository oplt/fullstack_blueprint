"""Semantic judgments are bounded proposals, never authority to destroy a fact."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from backend.modules.ai.contracts import AiProviderResponse
from backend.modules.memory.config import MemoryConfig
from backend.modules.memory.consolidation import MemoryConsolidator
from backend.modules.memory.domain import (
    ConsolidationOperation,
    MemoryCandidate,
    MemoryItem,
    MemoryLevel,
    MemoryMetadata,
    MemoryType,
)
from backend.modules.memory.relations import identify_candidate


def item(content: str = "I prefer brief answers.", **metadata) -> MemoryItem:
    return MemoryItem(
        id="old",
        content=content,
        metadata=MemoryMetadata(
            user_id="u",
            agent_id="a",
            memory_level=MemoryLevel.USER,
            memory_type=MemoryType.PREFERENCE,
            **metadata,
        ),
    )


def judgment(candidate: str, existing: str, relation: str = "equivalent") -> dict:
    def fact(value: str, quote: str) -> dict:
        return {
            "subject": "user",
            "predicate": "answer_length",
            "value": value,
            "qualifiers": [],
            "quote": quote,
        }

    return {
        "assessments": [
            {
                "existing_id": "old",
                "relation": relation,
                "candidate": fact("brief", candidate),
                "existing": fact("brief", existing),
            }
        ]
    }


async def decide(candidate: MemoryCandidate, old: MemoryItem, payload: dict):
    gateway = AsyncMock()
    gateway.generate.return_value = AiProviderResponse(
        provider_key="test",
        model="test",
        output_json=payload,
    )
    consolidator = MemoryConsolidator()
    result = await consolidator.decide_semantic(
        candidate,
        [old],
        gateway=gateway,
        config=MemoryConfig.from_settings(),
    )
    return result, gateway


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "Ik geef de voorkeur aan korte antwoorden.",
        "Je préfère les réponses courtes.",
        "Kısa yanıtları tercih ederim.",
    ],
)
async def test_equivalent_multilingual_fact_has_evidence_and_identity(text: str) -> None:
    old = item()
    result, gateway = await decide(
        MemoryCandidate(content=text, memory_type=MemoryType.PREFERENCE),
        old,
        judgment(text, old.content),
    )
    assert result.operation == ConsolidationOperation.NONE
    assert result.existing_id == "old"
    request = gateway.generate.call_args.args[0]
    assert request.structured_schema
    assert request.max_output_tokens <= 2400


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change", ["target", "quote", "subject", "predicate", "qualifiers", "value"]
)
async def test_invalid_or_different_identity_cannot_drop_candidate(change: str) -> None:
    text = "Please give me concise answers."
    old = item()
    payload = judgment(text, old.content)
    assessment = payload["assessments"][0]
    if change == "target":
        assessment["existing_id"] = "not-authorized"
    elif change == "quote":
        assessment["candidate"]["quote"] = "invented evidence"
    elif change == "qualifiers":
        assessment["candidate"]["qualifiers"] = ["only at work"]
    else:
        assessment["candidate"][change] = "another identity"
    result, _ = await decide(
        MemoryCandidate(content=text, memory_type=MemoryType.PREFERENCE),
        old,
        payload,
    )
    assert result.operation == ConsolidationOperation.ADD


@pytest.mark.asyncio
@pytest.mark.parametrize("relation", ["contradicts", "extends", "uncertain", "unrelated"])
async def test_semantic_relation_never_destroys_predecessor(relation: str) -> None:
    text = "I now prefer detailed answers."
    old = item()
    payload = judgment(text, old.content, relation)
    payload["assessments"][0]["candidate"]["value"] = "detailed"
    result, _ = await decide(
        MemoryCandidate(content=text, memory_type=MemoryType.PREFERENCE),
        old,
        payload,
    )
    assert result.operation == ConsolidationOperation.ADD
    if relation in {"contradicts", "extends"}:
        assert result.relations[0]["existing_id"] == "old"
        assert result.relations[0]["relation"] == relation


@pytest.mark.asyncio
async def test_disjoint_validity_does_not_create_conflict() -> None:
    now = datetime.now(UTC)
    text = "I will prefer detailed answers next month."
    old = item(expires_at=now + timedelta(days=1))
    candidate = MemoryCandidate(
        content=text,
        memory_type=MemoryType.PREFERENCE,
        valid_from=now + timedelta(days=2),
    )
    result, _ = await decide(candidate, old, judgment(text, old.content, "contradicts"))
    assert result.operation == ConsolidationOperation.ADD
    assert result.relations == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["expired", "pending", "historical", "secret"])
async def test_ineligible_records_never_reach_model(kind: str) -> None:
    old = item()
    if kind == "expired":
        old.metadata.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    elif kind == "pending":
        old.metadata.provenance["status"] = "pending_confirmation"
    elif kind == "historical":
        old.metadata.memory_type = MemoryType.EVENT
    else:
        old.content = "api_key=sk-secret-value"
    candidate = MemoryCandidate(
        content="I like short responses.", memory_type=MemoryType.PREFERENCE
    )
    result, gateway = await decide(candidate, old, {})
    assert result.operation == ConsolidationOperation.ADD
    gateway.generate.assert_not_awaited()


@pytest.mark.asyncio
async def test_model_failure_preserves_candidate() -> None:
    gateway = AsyncMock()
    gateway.generate.side_effect = TimeoutError
    result = await MemoryConsolidator().decide_semantic(
        MemoryCandidate(content="I like short responses.", memory_type=MemoryType.PREFERENCE),
        [item()],
        gateway=gateway,
        config=MemoryConfig.from_settings(),
    )
    assert result.operation == ConsolidationOperation.ADD


def test_expired_exact_duplicate_does_not_suppress_new_fact() -> None:
    old = item(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    result = MemoryConsolidator().decide(
        MemoryCandidate(content=old.content, memory_type=MemoryType.PREFERENCE),
        [old],
    )
    assert result.operation == ConsolidationOperation.ADD


@pytest.mark.asyncio
async def test_canonical_identity_requires_exact_source_evidence():
    candidate = MemoryCandidate(content="I prefer short answers.")
    gateway = AsyncMock()
    gateway.generate.return_value = AiProviderResponse(
        provider_key="test",
        model="test",
        output_json={
            "subject": "user",
            "predicate": "answer_length",
            "value": "brief",
            "qualifiers": [],
            "quote": candidate.content,
        },
    )
    result = await identify_candidate(
        candidate, gateway=gateway, config=MemoryConfig.from_settings()
    )
    assert result["predicate"] == "answer_length"
    gateway.generate.return_value.output_json["quote"] = "Fabricated quote"
    assert (
        await identify_candidate(
            candidate,
            gateway=gateway,
            config=MemoryConfig.from_settings(),
        )
        is None
    )


def test_recall_flags_conflicts_without_dropping_either_memory():
    old = item()
    new = item("I prefer detailed answers.")
    new.id = "new"
    new.metadata.provenance["consolidation"] = [{"relation": "contradicts", "existing_id": "old"}]
    results = MemoryConsolidator().mark_contradictions([old, new])
    assert [record.id for record in results] == ["old", "new"]
    assert old.metadata.provenance["conflicts_with"] == ["new"]
    assert new.metadata.provenance["conflicts_with"] == ["old"]


def test_identical_content_with_distinct_validity_is_not_collapsed():
    now = datetime.now(UTC)
    old = item(valid_from=now - timedelta(days=2), expires_at=now + timedelta(days=1))
    future = item(valid_from=now + timedelta(days=2))
    future.id = "future"
    assert len(MemoryConsolidator().consolidate([old, future])) == 2


@pytest.mark.asyncio
async def test_equivalent_with_distinct_validity_remains_separate():
    old = item()
    text = "Give me short responses."
    result, _ = await decide(
        MemoryCandidate(
            content=text,
            memory_type=MemoryType.PREFERENCE,
            valid_from=datetime.now(UTC) + timedelta(days=2),
        ),
        old,
        judgment(text, old.content),
    )
    assert result.operation == ConsolidationOperation.ADD


@pytest.mark.parametrize("stored", [None, [{"relation": "contradicts", "existing_id": []}]])
def test_malformed_relation_provenance_cannot_break_recall(stored):
    old = item()
    old.metadata.provenance["consolidation"] = stored
    assert MemoryConsolidator().mark_contradictions([old]) == [old]


@pytest.mark.asyncio
async def test_model_failure_marks_relation_unknown() -> None:
    gateway = AsyncMock()
    gateway.generate.side_effect = TimeoutError
    result = await MemoryConsolidator().decide_semantic(
        MemoryCandidate(content="I like short responses.", memory_type=MemoryType.PREFERENCE),
        [item()],
        gateway=gateway,
        config=MemoryConfig.from_settings(),
    )
    assert result.operation == ConsolidationOperation.ADD
    assert result.reason == "relation_unknown"
