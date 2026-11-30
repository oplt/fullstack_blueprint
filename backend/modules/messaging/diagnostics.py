"""Deployment-admin aggregate diagnostics; never select message contents or identities."""

from datetime import timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .errors import DIAGNOSTIC_ERROR_CODES, DiagnosticErrorCode
from .models import MessagingJob, now
from .schemas import JobStatus

ACTIVE = ("pending", "generating", "ready_to_send", "sending")
KNOWN_STATES = (*ACTIVE, "accepted", "failed", "uncertain", "cancelled")


class QueueCount(BaseModel):
    status: Literal[JobStatus, "other"]
    count: int


class FailureCount(BaseModel):
    code: DiagnosticErrorCode
    count: int


class QueueDiagnostics(BaseModel):
    counts: list[QueueCount]
    failures_last_24_hours: list[FailureCount]
    oldest_queued_seconds: int


async def queue_diagnostics(db: AsyncSession) -> QueueDiagnostics:
    status = case((MessagingJob.status.in_(KNOWN_STATES), MessagingJob.status), else_="other")
    counts = (await db.execute(select(status, func.count()).group_by(status))).all()
    code = case((MessagingJob.error.in_(DIAGNOSTIC_ERROR_CODES), MessagingJob.error), else_="other")
    failures = (
        await db.execute(
            select(code, func.count())
            .where(
                MessagingJob.error.is_not(None),
                MessagingJob.created_at >= now() - timedelta(days=1),
            )
            .group_by(code)
        )
    ).all()
    oldest = await db.scalar(
        select(func.min(MessagingJob.created_at)).where(MessagingJob.status.in_(ACTIVE))
    )
    return QueueDiagnostics(
        counts=[
            QueueCount.model_validate({"status": state, "count": count}) for state, count in counts
        ],
        failures_last_24_hours=[
            FailureCount.model_validate({"code": value, "count": count})
            for value, count in failures
        ],
        oldest_queued_seconds=max(0, int((now() - oldest).total_seconds())) if oldest else 0,
    )
