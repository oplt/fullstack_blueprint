"""The unified assistant has no keyword, manual mode or intent routing."""

import pytest
from backend.modules.ai.schemas import AiPageContext, AiStreamRequest
from backend.modules.ai.stream_routes import (
    _mcp_connection_scope,
    _requires_explicit_retrieval,
)
from pydantic import ValidationError


def request(**overrides) -> AiStreamRequest:
    return AiStreamRequest(**{"user_prompt": "Explain Docker", **overrides})


@pytest.mark.parametrize("field", ["intent_mode", "assistant_mode", "system_prompt"])
def test_manual_mode_and_client_instruction_fields_are_rejected(field):
    with pytest.raises(ValidationError):
        request(**{field: "chat"})


def test_input_source_records_text_and_voice_provenance():
    assert request().source == "text"
    assert request(source="voice").source == "voice"


def test_text_and_voice_build_the_same_request_shape():
    text = request(user_prompt="Summarize the meeting")
    voice = request(user_prompt="Summarize the meeting", source="voice")
    assert text.model_dump(exclude={"source"}) == voice.model_dump(exclude={"source"})
    assert text.source != voice.source


def test_explicit_page_resources_require_prefetched_evidence():
    page = AiPageContext(module="rag", document_ids=["document-1"])
    assert _requires_explicit_retrieval(request(), page) is True


def test_explicit_retrieval_control_is_honoured_for_dedicated_clients():
    assert _requires_explicit_retrieval(request(retrieval_mode="required"), None) is True
    assert _requires_explicit_retrieval(request(retrieval_mode="disabled"), None) is False


def test_mcp_is_a_connection_scope_not_a_prompt_mode():
    assert _mcp_connection_scope(request()) is None
    assert _mcp_connection_scope(request(mcp_connection_id="connection-1")) == "connection-1"


def test_mcp_prompt_prefix_has_no_special_meaning():
    payload = request(user_prompt="mcp:github find issues")
    assert _mcp_connection_scope(payload) is None
