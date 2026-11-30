import pytest
from backend.modules.ai.schemas import AiStreamRequest
from backend.modules.ai.stream_routes import _intent_runtime
from fastapi import HTTPException


def request(**overrides) -> AiStreamRequest:
    return AiStreamRequest(user_prompt="Explain Docker", **overrides)


def test_intent_defaults_to_auto_for_legacy_clients():
    payload = request()
    assert payload.intent_mode == "auto"
    assert _intent_runtime(payload, False) == ("auto", True)


def test_chat_disables_retrieval_and_tools():
    assert _intent_runtime(request(intent_mode="chat", retrieval_mode="required"), False) == (
        "disabled",
        False,
    )


def test_documents_forces_required_retrieval_without_tools():
    assert _intent_runtime(request(intent_mode="documents"), False) == ("required", False)


@pytest.mark.parametrize("mode", ["notes", "actions", "meeting"])
def test_unimplemented_modes_fail_closed(mode):
    with pytest.raises(HTTPException) as error:
        _intent_runtime(request(intent_mode=mode), False)
    assert error.value.status_code == 422


def test_external_tools_cannot_override_dedicated_intent():
    with pytest.raises(HTTPException) as error:
        _intent_runtime(request(intent_mode="documents"), True)
    assert error.value.status_code == 422
