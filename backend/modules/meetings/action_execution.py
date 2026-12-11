"""Canonical meeting-action commands, parameter hashes and execution keys."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from backend.modules.meetings.evidence import validate_evidence
from pydantic import BaseModel, Field

MeetingToolIdentifier = Literal[
    "projects.create",
    "projects.create_task",
    "projects.update_task",
    "projects.move_task",
    "notes.create",
    "calendar.create_event",
]

_ACTION_TO_TOOL = {
    "project.create": "projects.create",
    "task.create": "projects.create_task",
    "task.update": "projects.update_task",
    "task.move": "projects.move_task",
    "note.create": "notes.create",
    "calendar.create_event": "calendar.create_event",
}


class MeetingActionCommand(BaseModel):
    proposal_id: str
    revision: int = Field(ge=1)
    tool_identifier: MeetingToolIdentifier
    parameters: dict[str, Any]
    evidence_ids: list[str] = Field(min_length=1)


def tool_identifier_for(action_type: str) -> str | None:
    return _ACTION_TO_TOOL.get(action_type)


def action_parameters(action, meeting) -> dict[str, Any]:
    """Build typed parameters from the current proposal state."""

    action_type = str(action.action_type)
    if action_type == "project.create":
        return {
            "name": action.title[:255],
            "description": action.description,
        }
    if action_type == "task.create":
        return {
            "project_id": meeting.project_id
            or dict(action.parameters_json or {}).get("project_id"),
            "title": action.title[:255],
            "description": action.description,
            "status": "backlog",
            "priority": action.priority,
            "due_date": action.due_date.isoformat() if action.due_date else None,
            "assignee_id": action.assignee_id,
        }
    return dict(action.parameters_json or {})


def canonical_parameters(tool_identifier: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {
        "tool_identifier": tool_identifier,
        "parameters": parameters,
    }


def parameters_hash(
    *,
    meeting_id: str,
    action_key: str,
    revision: int,
    tool_identifier: str,
    parameters: dict[str, Any],
) -> str:
    payload = canonical_parameters(tool_identifier, parameters)
    payload.update(
        {
            "meeting_id": meeting_id,
            "action_key": action_key,
            "revision": revision,
        }
    )
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def build_execution_key(  # noqa: PLR0913
    *,
    meeting_id: str,
    action_id: str,
    revision: int,
    tool_identifier: str,
    parameters: dict[str, Any],
    tenant_id: str,
    actor_id: str,
    tool_version: int,
) -> str:
    payload = {
        "meeting_id": meeting_id,
        "action_id": action_id,
        "revision": revision,
        "tool": tool_identifier,
        "tool_version": tool_version,
        "parameters": parameters,
        "tenant_id": tenant_id,
        "actor_id": actor_id,
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_request_key(*, meeting_id: str, tenant_id: str, actor_id: str, client_key: str) -> str:
    payload = [meeting_id, tenant_id, actor_id, client_key]
    digest = hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
    return f"meeting-request:{digest}"


def verify_action_evidence(action: Any, transcript: dict) -> None:
    if (
        not action.transcript_version
        or action.transcript_version != transcript["transcript_version"]
    ):
        raise ValueError("Proposal belongs to a different transcript revision")
    evidence = action.evidence_json or []
    ids = [
        segment_id
        for item in evidence
        if isinstance(item, dict) and isinstance(segment_id := item.get("segment_id"), str)
    ]
    if len(ids) != len(evidence) or evidence != validate_evidence(ids, transcript["segments"]):
        raise ValueError("Proposal evidence no longer matches the canonical transcript")


def execution_reference(output: Any) -> str | None:
    if not isinstance(output, dict):
        return None
    for key in ("task", "project", "note", "item"):
        value = output.get(key)
        if isinstance(value, dict) and isinstance(value.get("id"), str):
            return value["id"]
    return output.get("id") if isinstance(output.get("id"), str) else None
