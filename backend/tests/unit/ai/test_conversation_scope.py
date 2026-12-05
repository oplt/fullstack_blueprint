"""Conversations are bound to the workspace that created them."""

from types import SimpleNamespace

import pytest
from backend.modules.ai.errors import AiProviderError
from backend.modules.ai.streaming import AiStreamService


def conversation(metadata: dict):
    return SimpleNamespace(metadata_json=metadata)


def current(**overrides):
    values = {"organization_id": None, "project_id": None, "document_ids": None}
    values.update(overrides)
    return values


def test_same_scope_is_accepted():
    AiStreamService._validate_conversation_scope(
        conversation({"workspace_scope": current()}),
        current(),
    )


def test_organization_switch_is_rejected():
    with pytest.raises(AiProviderError):
        AiStreamService._validate_conversation_scope(
            conversation({"workspace_scope": current(organization_id="org-a")}),
            current(organization_id="org-b"),
        )


def test_project_switch_is_rejected():
    with pytest.raises(AiProviderError):
        AiStreamService._validate_conversation_scope(
            conversation({"workspace_scope": current(project_id="project-a")}),
            current(project_id="project-b"),
        )


def test_legacy_unscoped_conversation_requires_a_personal_conversation():
    AiStreamService._validate_conversation_scope(conversation({}), current())
    with pytest.raises(AiProviderError):
        AiStreamService._validate_conversation_scope(
            conversation({}), current(organization_id="org-a")
        )
    with pytest.raises(AiProviderError):
        AiStreamService._validate_conversation_scope(
            conversation({}), current(project_id="project-a")
        )


def test_partial_read_scope_only_checks_the_organization():
    AiStreamService._validate_conversation_scope(
        conversation({"workspace_scope": current(project_id="project-a")}),
        {"organization_id": None, "partial": True},
    )
