"""Resolve chat evidence against owned, non-redacted canonical messages."""

import hashlib

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.ai.models import AiConversation, AiConversationMessage, AiRun
from backend.modules.meetings.models import Meeting, MeetingActionProposal, MeetingDecision
from backend.modules.memory.domain import MemorySource
from backend.modules.memory.policies import contains_secret
from backend.modules.messaging.models import MessagingJob, MessagingLink
from backend.modules.speech.models import SpeechRecording


def content_revision(content: str) -> str:
    return hashlib.sha256(content.encode()).hexdigest()


def build_meeting_memory_content(
    *,
    meeting_id: str,
    transcript_version: int,
    decision=None,
    action=None,
) -> str:
    """Stage one explicitly confirmed meeting item, never the full transcript."""
    lines = [f"Meeting {meeting_id}. Transcript version {transcript_version}."]
    if decision is not None:
        lines.append(f"Confirmed decision [{decision.id}]: {decision.title}")
        if decision.rationale:
            lines.append(f"Rationale: {decision.rationale}")
    if action is not None:
        lines.append(f"Approved commitment [{action.id}]: {action.title}")
        if action.description:
            lines.append(f"Details: {action.description}")
        if action.due_date:
            lines.append(f"Due date: {action.due_date.isoformat()}")
    return "\n".join(lines)


def meeting_decision_source_ref(
    *, meeting_id: str, transcript_version: int, decision_id: str
) -> str:
    return f"meeting:{meeting_id}:transcript:{transcript_version}:decision:{decision_id}"


def meeting_action_source_ref(
    *, meeting_id: str, transcript_version: int, action_id: str, revision: int
) -> str:
    return (
        f"meeting:{meeting_id}:transcript:{transcript_version}:"
        f"action:{action_id}:revision:{revision}"
    )


def messaging_source_ref(job_id: str) -> str:
    return f"messaging:{job_id}"


class MemorySourceRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def owned_run(
        self,
        *,
        user_id: str,
        run_id: str,
        agent_id: str,
        project_id: str | None = None,
    ) -> AiRun | None:
        """Resolve an owned durable run; client IDs are never authorization."""
        result = await self.db.execute(
            select(AiRun)
            .where(
                AiRun.user_id == user_id,
                or_(AiRun.agent_run_id == run_id, AiRun.id == run_id),
            )
            .order_by(AiRun.created_at.desc())
            .limit(1)
        )
        run = result.scalar_one_or_none()
        if run is None or run.agent_id != agent_id:
            return None
        run_project = (run.variables_json or {}).get("project_id")
        if run_project != project_id:
            return None
        return run

    async def resolve_source(  # noqa: PLR0913 - explicit source adapter contract
        self,
        *,
        user_id: str,
        message_id: str,
        project_id: str | None,
        run_id: str | None,
        agent_id: str = "default",
        source_kind: str | None = None,
        source_item_id: str | None = None,
        expected_text: str | None = None,
    ) -> dict | None:
        """Return canonical content and evidence by explicit durable source kind.

        Raw queue text is never authoritative. Every adapter re-authorizes the
        owner, source status and project before returning content.
        """
        kind = (source_kind or MemorySource.CHAT.value).strip().lower()
        if kind in {MemorySource.CHAT.value, MemorySource.AGENT.value}:
            resolved = await self._resolve_message(
                user_id=user_id,
                message_id=message_id,
                expected_text=expected_text,
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
            )
        elif kind == MemorySource.MEETING.value:
            resolved = await self._resolve_meeting(
                user_id=user_id,
                meeting_id=message_id,
                item_id=source_item_id,
                expected_text=expected_text,
                project_id=project_id,
            )
        elif kind == MemorySource.MESSAGING.value:
            resolved = await self._resolve_messaging(
                user_id=user_id,
                job_id=message_id,
                expected_text=expected_text,
                project_id=project_id,
            )
        else:
            # MCP/tool output has no approved durable memory contract.
            resolved = None
        if resolved is None:
            return None
        content, evidence = resolved
        return {"content": content, **evidence}

    async def resolve_chat(  # noqa: PLR0913 - backward-compatible adapter
        self,
        *,
        user_id: str,
        message_id: str,
        expected_text: str,
        project_id: str | None,
        run_id: str | None,
        agent_id: str = "default",
        source_kind: str | None = None,
        source_item_id: str | None = None,
    ) -> list[dict]:
        resolved = await self.resolve_source(
            user_id=user_id,
            message_id=message_id,
            expected_text=expected_text,
            project_id=project_id,
            run_id=run_id,
            agent_id=agent_id,
            source_kind=source_kind,
            source_item_id=source_item_id,
        )
        if resolved is None:
            return []
        return [{key: value for key, value in resolved.items() if key != "content"}]

    async def _resolve_message(  # noqa: PLR0911 - canonical source gates
        self,
        *,
        user_id: str,
        message_id: str,
        expected_text: str | None,
        project_id: str | None,
        run_id: str | None,
        agent_id: str,
    ) -> tuple[str, dict] | None:
        result = await self.db.execute(
            select(AiConversationMessage, AiConversation.metadata_json)
            .join(AiConversation, AiConversation.id == AiConversationMessage.conversation_id)
            .where(
                AiConversationMessage.id == message_id,
                AiConversationMessage.user_id == user_id,
                AiConversation.user_id == user_id,
                AiConversationMessage.role == "user",
                AiConversationMessage.redacted.is_(False),
            )
        )
        row = result.first()
        if row is None:
            return await self._resolve_run(
                user_id=user_id,
                message_id=message_id,
                expected_text=expected_text,
                project_id=project_id,
                run_id=run_id,
                agent_id=agent_id,
            )
        message, context = row
        conversation_project = (context or {}).get("project_id")
        if conversation_project is not None and conversation_project != project_id:
            return None
        if message.run_id is None and project_id is not None:
            return None
        message_run = None
        if message.run_id is not None:
            if run_id is not None and message.run_id != run_id:
                return None
            message_run = await self.db.scalar(
                select(AiRun).where(
                    AiRun.id == message.run_id,
                    AiRun.user_id == user_id,
                    AiRun.agent_id == agent_id,
                    AiRun.status == "completed",
                )
            )
            if message_run is None or (
                project_id is not None
                and (message_run.variables_json or {}).get("project_id") != project_id
            ):
                return None
        content = message.content_json
        if isinstance(content, list):
            content = "\n".join(
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
        if not isinstance(content, str) or contains_secret(content):
            return None
        if expected_text is not None and content != expected_text:
            return None
        return content, {
            "source_message_id": message.id,
            "origin": "user",
            "kind": "chat",
            "revision": content_revision(content),
            "quote": content[:1000],
            "organization_id": (
                message_run.tenant_id
                if message_run is not None
                and isinstance(message_run.tenant_id, str)
                and message_run.tenant_id != user_id
                else None
            ),
        }

    async def _resolve_meeting(  # noqa: PLR0911 - fail-closed source gates
        self,
        *,
        user_id: str,
        meeting_id: str,
        item_id: str | None,
        expected_text: str | None,
        project_id: str | None,
    ) -> tuple[str, dict] | None:
        if not item_id or not project_id:
            return None
        meeting = await self.db.scalar(
            select(Meeting).where(
                Meeting.id == meeting_id,
                Meeting.user_id == user_id,
                Meeting.deleted_at.is_(None),
            )
        )
        if meeting is None or meeting.project_id != project_id:
            return None
        consent = (meeting.metadata_json or {}).get("recording_consent") or {}
        if not consent.get("acknowledged"):
            return None
        transcript_version = 0
        if meeting.recording_id:
            transcript_version = await self.db.scalar(
                select(SpeechRecording.transcript_version).where(
                    SpeechRecording.id == meeting.recording_id,
                    SpeechRecording.user_id == user_id,
                    SpeechRecording.deleted_at.is_(None),
                )
            )
            if transcript_version is None:
                return None

        decision = await self.db.scalar(
            select(MeetingDecision).where(
                MeetingDecision.id == item_id,
                MeetingDecision.meeting_id == meeting.id,
                MeetingDecision.status == "confirmed",
                MeetingDecision.transcript_version == transcript_version,
            )
        )
        if decision is not None:
            content = build_meeting_memory_content(
                meeting_id=meeting.id,
                transcript_version=transcript_version,
                decision=decision,
            )
            source_ref = meeting_decision_source_ref(
                meeting_id=meeting.id,
                transcript_version=transcript_version,
                decision_id=decision.id,
            )
            source_item_id = decision.id
        else:
            action = await self.db.scalar(
                select(MeetingActionProposal).where(
                    MeetingActionProposal.id == item_id,
                    MeetingActionProposal.meeting_id == meeting.id,
                    MeetingActionProposal.status == "approved",
                    MeetingActionProposal.approved_by == user_id,
                    MeetingActionProposal.assignee_id == user_id,
                    MeetingActionProposal.transcript_version == transcript_version,
                )
            )
            if action is None:
                return None
            content = build_meeting_memory_content(
                meeting_id=meeting.id,
                transcript_version=transcript_version,
                action=action,
            )
            source_ref = meeting_action_source_ref(
                meeting_id=meeting.id,
                transcript_version=transcript_version,
                action_id=action.id,
                revision=max(action.revision or 1, 1),
            )
            source_item_id = action.id

        if expected_text is not None and content != expected_text:
            return None
        if contains_secret(content):
            return None
        return content, {
            "source_message_id": meeting.id,
            "source_item_id": source_item_id,
            "source_ref": source_ref,
            "origin": "user",
            "kind": MemorySource.MEETING.value,
            "revision": content_revision(content),
            "quote": content[:1000],
        }

    async def _resolve_messaging(
        self,
        *,
        user_id: str,
        job_id: str,
        expected_text: str | None,
        project_id: str | None,
    ) -> tuple[str, dict] | None:
        job = await self.db.scalar(
            select(MessagingJob).where(
                MessagingJob.id == job_id,
                MessagingJob.direction == "inbound",
            )
        )
        if job is None:
            return None
        link = await self.db.scalar(
            select(MessagingLink).where(
                MessagingLink.id == job.link_id,
                MessagingLink.user_id == user_id,
                MessagingLink.status == "active",
            )
        )
        if link is None or job.project_id != project_id:
            return None
        text = (job.text or "").strip()
        if not text or contains_secret(text):
            return None
        if expected_text is not None and text != expected_text:
            return None
        return text, {
            "source_message_id": job.id,
            "source_item_id": job.id,
            "source_ref": messaging_source_ref(job.id),
            "origin": "user",
            "kind": MemorySource.MESSAGING.value,
            "revision": content_revision(text),
            "quote": text[:1000],
        }

    async def _resolve_run(  # noqa: PLR0911 - bounded canonical run resolution
        self, *, user_id, message_id, expected_text, project_id, run_id, agent_id
    ) -> tuple[str, dict] | None:
        result = await self.db.execute(
            select(AiRun).where(
                AiRun.id == message_id,
                AiRun.user_id == user_id,
                AiRun.status == "completed",
                AiRun.agent_id == agent_id,
                AiRun.agent_run_id == run_id,
            )
        )
        run = result.scalar_one_or_none()
        if run is None or (run.variables_json or {}).get("project_id") != project_id:
            return None
        variables = run.variables_json or {}
        text = variables.get("canonical_user_message")
        if not isinstance(text, str):
            candidate = variables.get("user_message")
            if not isinstance(candidate, str):
                return None
            text = candidate
        input_messages = run.input_messages_json or []
        user_inputs = [
            item.get("content")
            for item in input_messages
            if isinstance(item, dict) and item.get("role") == "user"
        ]
        if len(user_inputs) != 1 or user_inputs[0] != text:
            return None
        if not isinstance(text, str) or not text.strip():
            # A templated/legacy run without the durable user-authored input is
            # ambiguous; never fall back to system, template or injected text.
            return None
        if expected_text is not None and text != expected_text:
            return None
        if contains_secret(text):
            return None
        return text, {
            "source_message_id": run.id,
            "origin": "user",
            "kind": "agent",
            "revision": content_revision(text),
            "quote": text[:1000],
            "organization_id": (
                run.tenant_id
                if isinstance(run.tenant_id, str) and run.tenant_id != user_id
                else None
            ),
        }
