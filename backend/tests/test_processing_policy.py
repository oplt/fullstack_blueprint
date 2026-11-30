"""P0: central processing policy cannot be relaxed by clients."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from backend.core import processing_policy as policy
from backend.core.processing_policy import PolicyViolation, ProcessingPolicy
from backend.modules.ai.contracts import AiMessage, AiMessageRole, AiProviderRequest
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.identity.organizations import policy as organization_policy
from backend.modules.identity.organizations.schemas import OrganizationPolicyUpdate
from backend.modules.identity.organizations.service import OrganizationsService
from backend.modules.meetings import service as meetings_service
from backend.modules.notes import service as notes_service
from backend.modules.rag.ingestion import DocumentIngestionService
from backend.modules.rag.repository import RagRepository
from backend.modules.rag.service import RagDocumentService
from backend.modules.speech import router as speech_router
from backend.modules.speech import service as speech_service
from backend.modules.speech.provider import SpeechError
from backend.modules.speech.schemas import LiveSessionCreate
from backend.modules.speech.streaming import LiveSession


def test_client_cannot_relax_server_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "local_only")
    assert policy.resolve_policy(requested="cloud_allowed") is ProcessingPolicy.LOCAL_ONLY
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "hybrid")
    assert policy.resolve_policy(requested="cloud_allowed") is ProcessingPolicy.HYBRID
    assert policy.resolve_policy(requested="local_only") is ProcessingPolicy.LOCAL_ONLY


def test_confidential_recording_tightens_policy() -> None:
    recording = SimpleNamespace(
        retention="private", metadata_json={"processing_mode": "cloud_allowed"}
    )
    assert policy.recording_policy(recording) is ProcessingPolicy.LOCAL_ONLY


def test_nested_processing_policy_cannot_relax_confidential_context(monkeypatch) -> None:
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "cloud_allowed")
    with (
        policy.use_policy(ProcessingPolicy.LOCAL_ONLY),
        policy.use_policy(ProcessingPolicy.CLOUD_ALLOWED),
    ):
        assert policy.current_policy() is ProcessingPolicy.LOCAL_ONLY
        assert policy.recording_policy(None) is ProcessingPolicy.LOCAL_ONLY


def test_server_policy_change_restricts_existing_context(monkeypatch) -> None:
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "cloud_allowed")
    with policy.use_policy(ProcessingPolicy.CLOUD_ALLOWED):
        monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "local_only")
        assert policy.current_policy() is ProcessingPolicy.LOCAL_ONLY


@pytest.mark.asyncio
async def test_organization_setting_tightens_request_and_worker(monkeypatch) -> None:
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "cloud_allowed")
    db = SimpleNamespace()
    lookup = AsyncMock(return_value=SimpleNamespace(processing_policy="local_only"))
    monkeypatch.setattr(organization_policy, "get_organization", lookup)
    assert (
        await organization_policy.resolve_for_organization(db, "org") is ProcessingPolicy.LOCAL_ONLY
    )
    with pytest.raises(PolicyViolation):
        policy.ensure_embeddings_allowed(
            await organization_policy.resolve_for_organization(db, "org"), provider_key="openai"
        )


@pytest.mark.asyncio
async def test_missing_organization_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(organization_policy, "get_organization", AsyncMock(return_value=None))
    with pytest.raises(PolicyViolation):
        await organization_policy.resolve_for_organization(SimpleNamespace(), "deleted")


@pytest.mark.asyncio
async def test_organization_local_only_blocks_one_shot_remote_audio(monkeypatch) -> None:
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "cloud_allowed")
    monkeypatch.setattr(speech_service, "stt_engine_is_remote", lambda: True)
    monkeypatch.setattr(
        speech_service,
        "resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.LOCAL_ONLY),
    )
    service = speech_service.SpeechService(SimpleNamespace(in_transaction=lambda: False))
    service.engine.transcribe_upload = AsyncMock()
    with pytest.raises(SpeechError):
        await service.transcribe_upload(
            SimpleNamespace(), user_id="user", organization_id="org", persist_audio=False
        )
    service.engine.transcribe_upload.assert_not_awaited()


@pytest.mark.asyncio
async def test_note_enrichment_uses_organization_policy(monkeypatch) -> None:
    note = SimpleNamespace(
        id="note",
        organization_id="org",
        recording_id=None,
        title="Title",
        body="Secret note",
        category="idea",
        tags_json=[],
    )
    db = SimpleNamespace(commit=AsyncMock())
    service = notes_service.NotesService(db)
    service._owned = AsyncMock(return_value=note)
    service.repo.add_version = AsyncMock()
    enrichment = notes_service._NoteEnrichment(
        title="Title", summary="Secret note", category="idea", improved_text="Secret note"
    )
    service._llm_enrich = AsyncMock(return_value=(enrichment, "fallback"))
    monkeypatch.setattr(
        notes_service,
        "resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.LOCAL_ONLY),
        raising=False,
    )
    await service.enrich("note", "user", "org")
    assert service._llm_enrich.await_args.args[1] is ProcessingPolicy.LOCAL_ONLY


@pytest.mark.asyncio
async def test_meeting_index_skips_remote_embedding_for_local_organization(monkeypatch) -> None:
    monkeypatch.setattr(meetings_service.settings, "RAG_ENABLED", True)
    monkeypatch.setattr(meetings_service.settings, "RAG_EMBEDDING_PROVIDER", "openai")
    monkeypatch.setattr(
        meetings_service,
        "resolve_for_organization",
        AsyncMock(return_value=ProcessingPolicy.LOCAL_ONLY),
        raising=False,
    )
    create = AsyncMock()
    monkeypatch.setattr(
        meetings_service,
        "RagDocumentService",
        lambda _db: SimpleNamespace(create_from_text=create),
    )
    meeting = SimpleNamespace(
        id="meeting",
        organization_id="org",
        recording_id=None,
        metadata_json={},
        user_id="user",
        title="Confidential",
        summary="",
        project_id=None,
    )
    await meetings_service.MeetingsService(SimpleNamespace())._index_transcript(
        meeting, {}, [{"id": "segment", "text": "secret", "start_ms": 0, "end_ms": 1}]
    )
    create.assert_not_awaited()


@pytest.mark.asyncio
async def test_meeting_document_keeps_organization_for_queued_indexing() -> None:
    service = RagDocumentService(SimpleNamespace())
    service.ingestion.upload_document = AsyncMock(side_effect=RuntimeError("queued"))
    with pytest.raises(RuntimeError, match="queued"):
        await service.create_from_text(
            user_id="user",
            organization_id="org",
            title="Meeting",
            description=None,
            content="secret",
            content_type="text/plain",
        )
    assert service.ingestion.upload_document.await_args.kwargs["organization_id"] == "org"


@pytest.mark.asyncio
async def test_rag_dedupe_requires_exact_organization_scope() -> None:
    db = SimpleNamespace(
        execute=AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: None))
    )
    repo = RagRepository(db)
    for organization_id, expected in ((None, "IS NULL"), ("org", "= :organization_id_1")):
        await repo.find_document_by_checksum(
            user_id="user", checksum_sha256="a" * 64, organization_id=organization_id
        )
        statement = db.execute.await_args.args[0]
        assert f"rag_documents.organization_id {expected}" in str(statement)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("saved_policy", "org_policy"),
    [
        ("local_only", ProcessingPolicy.CLOUD_ALLOWED),
        ("cloud_allowed", ProcessingPolicy.LOCAL_ONLY),
    ],
)
async def test_queued_indexing_keeps_confidential_embedding_policy(
    monkeypatch, saved_policy: str, org_policy: ProcessingPolicy
) -> None:
    document = SimpleNamespace(
        id="doc",
        user_id="user",
        project_id=None,
        organization_id="org",
        original_filename="meeting.txt",
        content_type="text/plain",
        storage_path=None,
        metadata_json=f'{{"_processing_policy": "{saved_policy}"}}',
    )
    job = SimpleNamespace(
        id="job",
        document_id="doc",
        user_id="user",
        project_id=None,
        started_at=datetime.now(UTC),
    )
    service = object.__new__(DocumentIngestionService)
    service.db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock(), rollback=AsyncMock())
    service.config = SimpleNamespace(
        enabled=True,
        max_file_bytes=1024,
        max_ingestion_chunks=10,
        max_document_pages=10,
        max_document_characters=1024,
        malware_scan_required=False,
    )
    service.repo = SimpleNamespace(
        get_ingestion_job=AsyncMock(return_value=job),
        claim_ingestion_job=AsyncMock(return_value=True),
        has_published_content=AsyncMock(return_value=False),
        update_document_status=AsyncMock(),
    )
    service._get_document_for_indexing = AsyncMock(return_value=document)
    service._update_ingestion_progress = AsyncMock()
    service._record_ingestion_failure = AsyncMock(return_value=False)
    service.safety = SimpleNamespace(scan=AsyncMock(return_value=SimpleNamespace(status="clean")))
    service.parser = SimpleNamespace(
        parse_bytes=AsyncMock(
            return_value=[SimpleNamespace(content="secret", page_number=None, metadata={})]
        )
    )
    service.chunker = SimpleNamespace(
        chunk=AsyncMock(
            return_value=[
                SimpleNamespace(content="secret", chunk_index=0, metadata={}, embedding=None)
            ]
        )
    )
    service.policy = SimpleNamespace(contains_prompt_injection=lambda _text: False)
    monkeypatch.setattr(
        "backend.modules.rag.ingestion.resolve_for_organization",
        AsyncMock(return_value=org_policy),
    )
    observed = []

    async def check_embedding(_chunks, *, attempt_args):
        del attempt_args
        observed.append(policy.current_policy())
        policy.ensure_embeddings_allowed(policy.current_policy(), provider_key="openai")

    service._embed_retrieval_chunks = check_embedding
    with pytest.raises(HTTPException):
        await service.index_document(
            document_id="doc", user_id="user", job_id="job", file_content=b"secret"
        )
    assert observed == [ProcessingPolicy.LOCAL_ONLY]


@pytest.mark.asyncio
async def test_live_flush_refreshes_policy_before_remote_transfer(monkeypatch) -> None:
    session = LiveSession(
        session_id="session",
        user_id="user",
        mode="meeting",
        recording_id=None,
        organization_id="org",
        processing_policy="cloud_allowed",
    )
    refresh = AsyncMock(
        side_effect=lambda target: setattr(target, "processing_policy", "local_only")
    )
    monkeypatch.setattr(speech_router, "_refresh_live_policy", refresh, raising=False)
    seen = []

    async def transcribe(target, *, final):
        del final
        seen.append(target.processing_policy)
        raise SpeechError(409, "remote audio blocked")

    monkeypatch.setattr(speech_router, "transcribe_live", transcribe)
    websocket = SimpleNamespace(send_text=AsyncMock())
    assert not await speech_router._send_live_result(
        websocket, session, final=False, lock=asyncio.Lock()
    )
    refresh.assert_awaited_once_with(session)
    assert seen == ["local_only"]


@pytest.mark.asyncio
async def test_only_organization_admin_can_change_policy() -> None:
    organization = SimpleNamespace(
        processing_policy="cloud_allowed",
        id="org",
        owner_id="admin",
        name="Example",
        slug="example",
        created_at=datetime.now(UTC),
    )
    db = SimpleNamespace(commit=AsyncMock(), refresh=AsyncMock())
    service = OrganizationsService(db)
    service._get_admin_or_owner = AsyncMock(return_value=organization)
    updated = await service.update_processing_policy(
        "org", "admin", OrganizationPolicyUpdate(processing_policy="local_only")
    )
    assert organization.processing_policy == "local_only"
    assert updated.processing_policy == "local_only"
    service._get_admin_or_owner.assert_awaited_once_with("org", "admin")


@pytest.mark.asyncio
async def test_private_recording_live_session_cannot_choose_cloud(monkeypatch) -> None:
    monkeypatch.setattr(policy.settings, "STT_LIVE_ENABLED", True)
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "cloud_allowed")
    repository = SimpleNamespace(
        get_recording=AsyncMock(return_value=SimpleNamespace(retention="private", metadata_json={}))
    )
    monkeypatch.setattr(speech_router, "_service", lambda _db: SimpleNamespace(repo=repository))
    create = AsyncMock(return_value={"session_id": "s"})
    monkeypatch.setattr(speech_router, "create_live_session", create)
    await speech_router.create_live_transcription_session(
        LiveSessionCreate(recording_id="recording", processing_policy="cloud_allowed"),
        db=object(),
        current_user=SimpleNamespace(id="user"),
        organization_id=None,
    )
    assert create.await_args.kwargs["processing_policy"] == "local_only"


def test_local_only_blocks_remote_text_audio_tools_and_embeddings() -> None:
    with pytest.raises(PolicyViolation):
        policy.ensure_text_allowed(ProcessingPolicy.LOCAL_ONLY, provider_key="openai")
    with pytest.raises(PolicyViolation):
        policy.ensure_audio_allowed(ProcessingPolicy.LOCAL_ONLY, remote=True)
    with pytest.raises(PolicyViolation):
        policy.ensure_embeddings_allowed(ProcessingPolicy.LOCAL_ONLY, provider_key="openai")
    with pytest.raises(PolicyViolation):
        policy.ensure_external_tool_allowed(ProcessingPolicy.LOCAL_ONLY, "mcp.search")
    policy.ensure_text_allowed(ProcessingPolicy.HYBRID, provider_key="openai")
    policy.ensure_audio_allowed(ProcessingPolicy.CLOUD_ALLOWED, remote=True)


@pytest.mark.asyncio
async def test_gateway_blocks_remote_provider_under_local_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = SimpleNamespace(key="openai", generate_contract=AsyncMock())
    gateway = AiModelGateway()
    monkeypatch.setattr(
        gateway, "select", lambda *_args, **_kwargs: (provider, None, "remote-model")
    )
    request = AiProviderRequest(
        model="remote-model",
        messages=[AiMessage(role=AiMessageRole.USER, content="secret")],
    )
    with policy.use_policy(ProcessingPolicy.LOCAL_ONLY), pytest.raises(PolicyViolation):
        await gateway.generate(request)
    provider.generate_contract.assert_not_awaited()


@pytest.mark.asyncio
async def test_gateway_blocks_remote_stream_and_embeddings_under_local_only(monkeypatch) -> None:
    calls = []

    async def stream_contract(_request):
        calls.append("stream")
        yield None

    provider = SimpleNamespace(
        key="openai", stream_contract=stream_contract, embed_texts=AsyncMock()
    )
    gateway = AiModelGateway()
    monkeypatch.setattr(
        gateway, "select", lambda *_args, **_kwargs: (provider, None, "remote-model")
    )
    monkeypatch.setattr(gateway.providers, "get", lambda _key: provider)
    request = AiProviderRequest(
        model="remote-model",
        messages=[AiMessage(role=AiMessageRole.USER, content="secret")],
    )
    with policy.use_policy(ProcessingPolicy.LOCAL_ONLY):
        with pytest.raises(PolicyViolation):
            await anext(gateway.stream(request))
        with pytest.raises(PolicyViolation):
            await gateway.embed_texts(["secret"], provider_key="openai")
    assert calls == []
    provider.embed_texts.assert_not_awaited()


def test_compatible_provider_loopback_is_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy.settings, "AI_COMPATIBLE_BASE_URL", "http://127.0.0.1:11434/v1")
    assert policy.provider_is_remote("openai_compatible") is False
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "local_only")
    policy.ensure_text_allowed(ProcessingPolicy.LOCAL_ONLY, provider_key="openai_compatible")
    policy.ensure_embeddings_allowed(ProcessingPolicy.LOCAL_ONLY, provider_key="openai_compatible")


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.example.com/v1",
        "http://127.0.0.1.evil.example/v1",
        "http://localhost@evil.example/v1",
        "ftp://127.0.0.1/v1",
    ],
)
def test_compatible_provider_external_endpoints_are_remote(
    monkeypatch: pytest.MonkeyPatch, base_url: str
) -> None:
    monkeypatch.setattr(policy.settings, "AI_COMPATIBLE_BASE_URL", base_url)
    assert policy.provider_is_remote("openai_compatible") is True


def test_compatible_provider_private_ip_requires_explicit_trust(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(policy.settings, "AI_COMPATIBLE_BASE_URL", "http://192.168.1.10:8000/v1")
    assert policy.provider_is_remote("openai_compatible") is True
    monkeypatch.setattr(
        policy.settings,
        "AI_TRUSTED_INFERENCE_ENDPOINTS",
        "192.168.1.10:8000",
    )
    assert policy.provider_is_remote("openai_compatible") is False


def test_local_only_blocks_external_compatible_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy.settings, "AI_COMPATIBLE_BASE_URL", "https://api.example.com/v1")
    monkeypatch.setattr(policy.settings, "PROCESSING_POLICY", "local_only")
    with pytest.raises(PolicyViolation):
        policy.ensure_text_allowed(ProcessingPolicy.LOCAL_ONLY, provider_key="openai_compatible")


def test_link_local_metadata_endpoint_is_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy.settings, "AI_COMPATIBLE_BASE_URL", "http://169.254.169.254/latest")
    assert policy.provider_is_remote("openai_compatible") is True


@pytest.mark.parametrize(
    "base_url",
    [
        "http://0.0.0.0:11434/v1",
        "http://[::]:11434/v1",
        "http://169.254.169.254/latest",
        "http://user:pass@127.0.0.1:11434/v1",
        "http://127.0.0.1:99999/v1",
        "ftp://127.0.0.1/v1",
        "https://api.example.com/v1",
    ],
)
def test_untrusted_endpoint_forms_are_remote(
    monkeypatch: pytest.MonkeyPatch, base_url: str
) -> None:
    monkeypatch.setattr(policy.settings, "AI_COMPATIBLE_BASE_URL", base_url)
    assert policy.endpoint_is_local(base_url) is False
    assert policy.provider_is_remote("openai_compatible") is True


def test_docker_alias_requires_explicit_trust(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        policy.settings, "AI_COMPATIBLE_BASE_URL", "http://host.docker.internal:11434/v1"
    )
    monkeypatch.setattr(policy.settings, "AI_TRUSTED_INFERENCE_ENDPOINTS", "")
    assert policy.provider_is_remote("openai_compatible") is True
    monkeypatch.setattr(
        policy.settings,
        "AI_TRUSTED_INFERENCE_ENDPOINTS",
        "host.docker.internal:11434",
    )
    assert policy.provider_is_remote("openai_compatible") is False
