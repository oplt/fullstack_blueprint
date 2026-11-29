"""Persistence for meetings, participants, decisions and action proposals."""

from __future__ import annotations

from typing import Any

from backend.modules.meetings.models import (
    Meeting,
    MeetingActionProposal,
    MeetingDecision,
    MeetingParticipant,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


class MeetingsRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, *, user_id: str, **values: Any) -> Meeting:
        meeting = Meeting(user_id=user_id, **values)
        self.db.add(meeting)
        await self.db.flush()
        return meeting

    async def get(self, meeting_id: str, user_id: str) -> Meeting | None:
        result = await self.db.execute(
            select(Meeting).where(
                Meeting.id == meeting_id,
                Meeting.user_id == user_id,
                Meeting.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def get_by_recording(self, recording_id: str, user_id: str) -> Meeting | None:
        result = await self.db.execute(
            select(Meeting).where(
                Meeting.recording_id == recording_id,
                Meeting.user_id == user_id,
                Meeting.deleted_at.is_(None),
            )
        )
        return result.scalar_one_or_none()

    async def list(
        self, user_id: str, *, limit: int, offset: int, status: str | None = None
    ) -> tuple[list[Meeting], int]:
        conditions = [Meeting.user_id == user_id, Meeting.deleted_at.is_(None)]
        if status:
            conditions.append(Meeting.status == status)
        total = await self.db.scalar(select(func.count()).select_from(Meeting).where(*conditions))
        result = await self.db.execute(
            select(Meeting)
            .where(*conditions)
            .order_by(Meeting.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all()), int(total or 0)

    async def add_participant(self, meeting: Meeting, **values: Any) -> MeetingParticipant:
        participant = MeetingParticipant(meeting_id=meeting.id, **values)
        self.db.add(participant)
        await self.db.flush()
        return participant

    async def list_participants(self, meeting_id: str) -> list[MeetingParticipant]:
        result = await self.db.execute(
            select(MeetingParticipant)
            .where(MeetingParticipant.meeting_id == meeting_id)
            .order_by(MeetingParticipant.speaker_label)
        )
        return list(result.scalars().all())

    async def add_decision(self, meeting: Meeting, **values: Any) -> MeetingDecision:
        decision = MeetingDecision(meeting_id=meeting.id, **values)
        self.db.add(decision)
        await self.db.flush()
        return decision

    async def list_decisions(self, meeting_id: str) -> list[MeetingDecision]:
        result = await self.db.execute(
            select(MeetingDecision)
            .where(MeetingDecision.meeting_id == meeting_id)
            .order_by(MeetingDecision.created_at)
        )
        return list(result.scalars().all())

    async def add_action(self, meeting: Meeting, **values: Any) -> MeetingActionProposal:
        action = MeetingActionProposal(meeting_id=meeting.id, **values)
        self.db.add(action)
        await self.db.flush()
        return action

    async def list_actions(self, meeting_id: str) -> list[MeetingActionProposal]:
        result = await self.db.execute(
            select(MeetingActionProposal)
            .where(MeetingActionProposal.meeting_id == meeting_id)
            .order_by(MeetingActionProposal.position)
        )
        return list(result.scalars().all())

    async def get_actions(
        self, meeting_id: str, action_ids: list[str]
    ) -> list[MeetingActionProposal]:
        if not action_ids:
            return []
        result = await self.db.execute(
            select(MeetingActionProposal).where(
                MeetingActionProposal.meeting_id == meeting_id,
                MeetingActionProposal.id.in_(action_ids),
            )
        )
        return list(result.scalars().all())

    async def clear_proposals(self, meeting_id: str) -> None:
        for decision in await self.list_decisions(meeting_id):
            await self.db.delete(decision)
        for action in await self.list_actions(meeting_id):
            await self.db.delete(action)
        await self.db.flush()
