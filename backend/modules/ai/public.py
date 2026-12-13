"""Conversation ownership decisions for resources linked to AI conversations."""

from sqlalchemy.ext.asyncio import AsyncSession

from backend.modules.ai.repository import AiRepository

__all__ = ["owns_conversation"]


async def owns_conversation(db: AsyncSession, user_id: str, conversation_id: str) -> bool:
    return await AiRepository(db).get_conversation_for_user(user_id, conversation_id) is not None
