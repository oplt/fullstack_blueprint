"""Canonical meeting action parameters, hashes and execution keys."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from backend.modules.meetings.action_execution import (
    build_execution_key,
    build_request_key,
    execution_reference,
    parameters_hash,
    tool_identifier_for,
    verify_action_evidence,
)


def test_legacy_and_current_action_types_map_to_registered_tools():
    assert tool_identifier_for("task.create") == "projects.create_task"
    assert tool_identifier_for("project.create") == "projects.create"
    assert tool_identifier_for("calendar.create_event") == "calendar.create_event"
    assert tool_identifier_for("unknown") is None


def test_execution_key_binds_tenant_actor_revision_and_parameters():
    base = dict(
        meeting_id="meeting-1",
        action_id="action-1",
        revision=1,
        tool_identifier="projects.create_task",
        parameters={"title": "Fix migration", "project_id": "project-1"},
        tenant_id="user-1",
        actor_id="user-1",
        tool_version=1,
    )
    first = build_execution_key(**base)
    assert first == build_execution_key(**base)
    assert first != build_execution_key(**{**base, "revision": 2})
    assert first != build_execution_key(**{**base, "tenant_id": "other"})
    assert first != build_execution_key(**{**base, "actor_id": "other"})
    assert first != build_execution_key(
        **{**base, "parameters": {"title": "Changed", "project_id": "project-1"}}
    )


def test_action_hash_changes_with_revision_and_parameters():
    base = dict(
        meeting_id="meeting-1",
        action_key="action-key",
        revision=1,
        tool_identifier="projects.create_task",
        parameters={"title": "Fix migration", "project_id": "project-1"},
    )
    first = parameters_hash(**base)
    assert first == parameters_hash(**base)
    assert first != parameters_hash(**{**base, "revision": 2})
    assert first != parameters_hash(
        **{**base, "parameters": {"title": "Other", "project_id": "project-1"}}
    )


def test_execution_reference_uses_created_resource_identity():
    assert execution_reference({"task": {"id": "task-1"}}) == "task-1"
    assert execution_reference({"project": {"id": "project-1"}}) == "project-1"
    assert execution_reference({"id": "plain"}) == "plain"
    assert execution_reference({"task": {}}) is None


def test_request_key_binds_actor_tenant_and_client_key():
    base = dict(meeting_id="meeting", tenant_id="tenant", actor_id="actor", client_key="retry")
    first = build_request_key(**base)
    assert first == build_request_key(**base)
    assert first != build_request_key(**{**base, "actor_id": "other"})
    assert first != build_request_key(**{**base, "tenant_id": "other"})


def test_execution_requires_exact_canonical_transcript_evidence():
    segment = {
        "id": "segment",
        "start_ms": 0,
        "end_ms": 1000,
        "text": "I will fix it",
        "speaker_id": None,
    }
    stored = {
        "segment_id": "segment",
        "speaker": None,
        "start_ms": 0,
        "end_ms": 1000,
        "text": "I will fix it",
    }
    action = SimpleNamespace(transcript_version=2, evidence_json=[stored])
    transcript = {"transcript_version": 2, "segments": [segment]}
    verify_action_evidence(action, transcript)
    with pytest.raises(ValueError):
        verify_action_evidence(action, {**transcript, "transcript_version": 3})
    with pytest.raises(ValueError):
        verify_action_evidence(action, {**transcript, "segments": [{**segment, "text": "Changed"}]})
