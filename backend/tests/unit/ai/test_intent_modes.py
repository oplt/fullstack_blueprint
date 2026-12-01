"""The unified assistant has no keyword or manual intent routing."""

from backend.modules.ai.schemas import AiPageContext, AiStreamRequest
from backend.modules.ai.stream_routes import (
    _legacy_mcp_connection,
    _requires_explicit_retrieval,
)


def request(**overrides) -> AiStreamRequest:
    return AiStreamRequest(user_prompt="Explain Docker", **overrides)


def test_legacy_intent_modes_do_not_change_execution():
    payload = request(intent_mode="chat")
    assert _requires_explicit_retrieval(payload, None) is False
    assert payload.intent_mode == "chat"  # accepted for compatibility only


def test_explicit_page_resources_require_prefetched_evidence():
    page = AiPageContext(module="rag", document_ids=["document-1"])
    assert _requires_explicit_retrieval(request(), page) is True


def test_legacy_retrieval_required_is_honoured_for_dedicated_clients():
    assert _requires_explicit_retrieval(request(retrieval_mode="required"), None) is True


def test_legacy_mcp_selection_becomes_a_connection_scope_only():
    assert _legacy_mcp_connection(request()) is None
    assert _legacy_mcp_connection(request(mcp_connection_id="connection-1")) == "connection-1"
    assert _legacy_mcp_connection(request(assistant_mode="mcp")) == ""
