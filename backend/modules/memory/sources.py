"""Resolve chat evidence against owned, non-redacted canonical messages."""

import hashlib

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.ai.models import AiConversation, AiConversationMessage, AiRun
from backend.modules.memory.policies import contains_secret


class MemorySourceRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def resolve_chat(
        self,
        *,
        user_id: str,
        message_id: str,
        expected_text: str,
        project_id: str | None,
        run_id: str | None,
        agent_id: str = "default",
    ) -> list[dict]:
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
        if (context or {}).get("project_id") != project_id:
            return []
        if message.run_id is not None and message.run_id != run_id:
            return []
        content = message.content_json
        if isinstance(content, list):
            content = "\n".join(
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
        if not isinstance(content, str) or content != expected_text or contains_secret(content):
            return []
        return [
            {
                "source_message_id": message.id,
                "origin": "user",
                "kind": "chat",
                "revision": hashlib.sha256(content.encode()).hexdigest(),
                "quote": content[:1000],
            }
        ]

    async def _resolve_run(
        self, *, user_id, message_id, expected_text, project_id, run_id, agent_id
    ):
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
            return []
        for message in run.input_messages_json or []:
            text = message.get("content") if isinstance(message, dict) else None
            if (
                isinstance(message, dict)
                and message.get("role") == "user"
                and isinstance(text, str)
                and expected_text
                and expected_text in text
                and not contains_secret(text)
            ):
                return [
                    {
                        "source_message_id": run.id,
                        "origin": "user",
                        "kind": "agent",
                        "revision": hashlib.sha256(text.encode()).hexdigest(),
                        "quote": expected_text[:1000],
                    }
                ]
        return []
