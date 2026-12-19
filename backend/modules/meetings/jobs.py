"""Durable asynchronous meeting analysis jobs."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import contextmanager
from time import perf_counter

from backend.core.config import settings
from backend.core.processing_policy import (
    strictest,
    use_policy,
)
from backend.modules.meetings.analysis_prompts import MEETING_ANALYSIS_PROMPT_VERSION
from backend.modules.meetings.checkpoints import AnalysisCheckpointGateway
from backend.modules.meetings.indexing_jobs import enqueue_minutes_indexing
from backend.modules.meetings.job_context import (
    chunk_digest,
    current_meeting_policy,
    matching_cached_chunks,
)
from backend.modules.meetings.leases import maintain_analysis_lease
from backend.workers.async_dispatch import (
    dispatch_background_job,
    resolve_celery_task,
    run_async_in_sync_context,
)

logger = logging.getLogger(__name__)


@contextmanager
def _observe_analysis_stage(stage: str, run_id: str):
    started = perf_counter()
    outcome = "success"
    try:
        yield
    except Exception:
        outcome = "failure"
        raise
    finally:
        duration = perf_counter() - started
        logger.info(
            "meeting_analysis_stage_complete",
            extra={
                "event": "meeting_analysis_stage_complete",
                "stage": stage,
                "analysis_run_id": run_id,
                "outcome": outcome,
                "duration_ms": round(duration * 1000, 2),
            },
        )
        with contextlib.suppress(Exception):
            from backend.core.observability.prometheus_metrics import (  # noqa: PLC0415
                meeting_analysis_stage_duration_seconds,
            )

            meeting_analysis_stage_duration_seconds.labels(stage=stage, outcome=outcome).observe(
                duration
            )


class _StaleAnalysisClaim(Exception):
    pass


def _retryable(exc: Exception) -> bool:
    from backend.modules.ai.errors import AiProviderError  # noqa: PLC0415
    from sqlalchemy.exc import OperationalError  # noqa: PLC0415

    if isinstance(exc, AiProviderError):
        return exc.retryable
    if isinstance(exc, (TimeoutError, ConnectionError, OperationalError)):
        return True
    return _retryable(exc.__cause__) if isinstance(exc.__cause__, Exception) else False


def _timed_out(exc: Exception) -> bool:
    from backend.modules.ai.errors import AiErrorKind, AiProviderError  # noqa: PLC0415

    if isinstance(exc, TimeoutError):
        return True
    if isinstance(exc, AiProviderError) and exc.kind == AiErrorKind.TIMEOUT:
        return True
    return _timed_out(exc.__cause__) if isinstance(exc.__cause__, Exception) else False


async def _record_failure(
    *,
    run_id: str,
    fencing_token: int,
    message: str,
    retryable: bool,
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker boundary
    from backend.modules.meetings.repository import MeetingsRepository  # noqa: PLC0415

    async with SessionLocal() as db:
        repo = MeetingsRepository(db)
        snapshot = await repo.get_analysis_run(run_id)
        if snapshot is None:
            return
        await repo.lock_meeting_for_analysis(snapshot.meeting_id)
        changed = await repo.fail_analysis_run(
            run_id,
            fencing_token=fencing_token,
            error_message=message,
            retryable=retryable,
        )
        if changed:
            run = await repo.get_analysis_run(run_id)
            if run is not None:
                meeting = await repo.get_meeting_unscoped(run.meeting_id)
                if meeting is not None:
                    if meeting.status == "processing":
                        meeting.status = "ready"
                    meeting.metadata_json = {
                        **(meeting.metadata_json or {}),
                        "analysis_status": "degraded" if not retryable else "retrying",
                        "analysis_reason": message[:200],
                    }
        await db.commit()


async def execute_meeting_analysis_job(  # noqa: C901, PLR0911, PLR0912, PLR0915
    analysis_run_id: str,
) -> None:
    """Claim, resume and atomically publish one analysis run."""

    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker boundary
    from backend.modules.ai.gateway import AiModelGateway  # noqa: PLC0415
    from backend.modules.meetings.action_resolution import meeting_local_date  # noqa: PLC0415
    from backend.modules.meetings.analysis import (  # noqa: PLC0415
        MeetingAnalysisService,
        MeetingAnalysisUnavailable,
    )
    from backend.modules.meetings.repository import MeetingsRepository  # noqa: PLC0415
    from backend.modules.meetings.service import MeetingsService  # noqa: PLC0415

    logger.info(
        "meeting_analysis_worker_entered",
        extra={"event": "meeting_analysis_worker_entered", "analysis_run_id": analysis_run_id},
    )
    async with SessionLocal() as db:
        service = MeetingsService(db)
        repo = service.repo
        run = await repo.get_analysis_run(analysis_run_id)
        if run is None or run.status in {"completed", "cancelled", "failed"}:
            logger.info(
                "meeting_analysis_claim_skipped",
                extra={
                    "analysis_run_id": analysis_run_id,
                    "status": run.status if run else "missing",
                },
            )
            return
        claimed = await repo.claim_analysis_run(
            analysis_run_id, lease_seconds=settings.MEETING_ANALYSIS_LEASE_SECONDS
        )
        if claimed is None:
            logger.warning(
                "meeting_analysis_claim_rejected",
                extra={
                    "event": "meeting_analysis_claim_rejected",
                    "analysis_run_id": analysis_run_id,
                },
            )
            await db.rollback()
            return
        fencing_token = claimed.fencing_token
        await db.commit()
        logger.info(
            "meeting_analysis_claimed",
            extra={
                "event": "meeting_analysis_claimed",
                "analysis_run_id": analysis_run_id,
                "attempt": claimed.attempts,
                "fencing_token": fencing_token,
            },
        )

        if not settings.MEETING_ANALYSIS_ENABLED:
            await _record_failure(
                run_id=analysis_run_id,
                fencing_token=fencing_token,
                message="Meeting analysis is disabled",
                retryable=False,
            )
            return

        try:
            async with maintain_analysis_lease(
                analysis_run_id, fencing_token, session_factory=SessionLocal
            ):
                meeting = await repo.get_meeting_unscoped(claimed.meeting_id)
                if meeting is None:
                    await _record_failure(
                        run_id=analysis_run_id,
                        fencing_token=fencing_token,
                        message="Meeting is no longer available",
                        retryable=False,
                    )
                    return
                transcript = await service.transcript(
                    meeting.id, meeting.user_id, meeting.organization_id
                )
                if (
                    transcript["transcript_id"] != claimed.transcript_id
                    or transcript["transcript_digest"] != claimed.transcript_digest
                ):
                    await _record_failure(
                        run_id=analysis_run_id,
                        fencing_token=fencing_token,
                        message="Transcript changed before analysis",
                        retryable=False,
                    )
                    return
                policy = await current_meeting_policy(service, meeting)
                if claimed.prompt_version != MEETING_ANALYSIS_PROMPT_VERSION:
                    raise MeetingAnalysisUnavailable(
                        "Analysis prompt version changed; start a fresh run"
                    )

                async def save_checkpoint(key: str, value: dict) -> None:
                    async with SessionLocal() as checkpoint_db:
                        saved = await MeetingsRepository(checkpoint_db).save_analysis_checkpoint(
                            analysis_run_id,
                            fencing_token=fencing_token,
                            key=key,
                            value=value,
                        )
                        if not saved:
                            raise _StaleAnalysisClaim()
                        await checkpoint_db.commit()

                async def check_context() -> None:
                    async with SessionLocal() as context_db:
                        context_service = MeetingsService(context_db)
                        current_meeting = await context_service.repo.get_meeting_unscoped(
                            meeting.id
                        )
                        if current_meeting is None:
                            raise _StaleAnalysisClaim()
                        current_policy = await current_meeting_policy(
                            context_service, current_meeting
                        )
                        if strictest(policy, current_policy) != policy:
                            raise MeetingAnalysisUnavailable("Meeting processing policy changed")
                        if not await context_service.repo.update_analysis_progress(
                            analysis_run_id, fencing_token=fencing_token, stage="analyzing"
                        ):
                            raise _StaleAnalysisClaim()
                        await context_db.commit()

                gateway = AnalysisCheckpointGateway(
                    AiModelGateway(),
                    cached=claimed.checkpoint_json or {},
                    save=save_checkpoint,
                    policy=policy,
                    check=check_context,
                )
                # The durable run owns retries; avoid nested extraction retries.
                analysis_service = MeetingAnalysisService(
                    gateway=gateway,
                    policy=policy,
                    max_attempts=1,
                    max_output_tokens=min(
                        settings.MEETING_ANALYSIS_SHORT_MAX_OUTPUT_TOKENS,
                        settings.MEETING_ANALYSIS_MAX_OUTPUT_TOKENS,
                    )
                    if sum(len(str(s.get("text") or "")) for s in transcript["segments"])
                    <= settings.MEETING_ANALYSIS_SHORT_TRANSCRIPT_MAX_CHARS
                    else settings.MEETING_ANALYSIS_MAX_OUTPUT_TOKENS,
                )
                chunks = analysis_service.plan_chunks(transcript["segments"])
                updated = await repo.update_analysis_progress(
                    analysis_run_id,
                    fencing_token=fencing_token,
                    stage="extracting",
                    total_chunks=len(chunks),
                    completed_chunks=0,
                    processing_policy=policy.value,
                    provider=analysis_service.provider_key,
                    model=analysis_service.model_name,
                )
                if not updated:
                    raise _StaleAnalysisClaim()
                await db.commit()

                completed_chunks = await repo.list_completed_analysis_chunks(analysis_run_id)
                cached = matching_cached_chunks(
                    completed_chunks,
                    chunks,
                    provider=analysis_service.provider_key,
                    model=analysis_service.model_name,
                    policy=policy,
                )
                await repo.update_analysis_progress(
                    analysis_run_id,
                    fencing_token=fencing_token,
                    stage="extracting",
                    completed_chunks=len(cached),
                )
                await db.commit()
                db.expunge_all()
                lock = asyncio.Lock()
                completed_indices = set(cached)

                async def on_chunk(index: int, result) -> None:
                    async with lock, SessionLocal() as chunk_db:
                        chunk_repo = MeetingsRepository(chunk_db)
                        digest = chunk_digest(
                            chunks[index],
                            provider=analysis_service.provider_key,
                            model=analysis_service.model_name,
                            policy=policy,
                        )
                        saved = await chunk_repo.save_analysis_chunk(
                            run_id=analysis_run_id,
                            chunk_index=index,
                            input_digest=digest,
                            fencing_token=fencing_token,
                            output_json=result.model_dump(mode="json"),
                            attempts=claimed.attempts,
                        )
                        if not saved:
                            raise _StaleAnalysisClaim()
                        completed_indices.add(index)
                        completed = len(completed_indices)
                        await chunk_repo.update_analysis_progress(
                            analysis_run_id,
                            fencing_token=fencing_token,
                            stage="extracting",
                            completed_chunks=completed,
                        )
                        await chunk_db.commit()

                run_timeout = min(
                    max(1, settings.CELERY_TASK_SOFT_TIME_LIMIT_SECONDS - 30),
                    settings.MEETING_ANALYSIS_SHORT_RUN_TIMEOUT_SECONDS
                    if len(chunks) == 1
                    else max(
                        settings.MEETING_ANALYSIS_SHORT_RUN_TIMEOUT_SECONDS,
                        len(chunks) * settings.MEETING_ANALYSIS_REQUEST_TIMEOUT_SECONDS * 3,
                    ),
                )
                with _observe_analysis_stage("analysis", analysis_run_id), use_policy(policy):
                    async with asyncio.timeout(run_timeout):
                        analysis = await analysis_service.analyze(
                            transcript["segments"],
                            meeting_date=meeting_local_date(
                                meeting.started_at or meeting.created_at, meeting.timezone
                            ),
                            cached=cached,
                            on_chunk=on_chunk,
                        )
                await repo.update_analysis_progress(
                    analysis_run_id,
                    fencing_token=fencing_token,
                    stage="reconciling",
                    provider=analysis_service.provider_key,
                    model=analysis_service.model_name,
                )
                await db.commit()

                async with SessionLocal() as publish_db:
                    publish_service = MeetingsService(publish_db)
                    publish_repo = publish_service.repo
                    current_meeting = await publish_repo.lock_meeting_for_analysis(meeting.id)
                    if current_meeting is None:
                        raise _StaleAnalysisClaim()
                    current = await publish_repo.get_analysis_run(analysis_run_id)
                    if (
                        current is None
                        or current.status != "running"
                        or current.fencing_token != fencing_token
                    ):
                        return
                    latest = await publish_repo.get_latest_analysis_run(meeting.id)
                    if latest is None or latest.id != analysis_run_id:
                        raise _StaleAnalysisClaim()
                    locked = await publish_repo.update_analysis_progress(
                        analysis_run_id, fencing_token=fencing_token, stage="publishing"
                    )
                    if not locked:
                        raise _StaleAnalysisClaim()
                    current_transcript = await publish_service.transcript(
                        current_meeting.id, current_meeting.user_id, current_meeting.organization_id
                    )
                    if current_transcript["transcript_digest"] != current.transcript_digest:
                        raise MeetingAnalysisUnavailable("Transcript changed before publication")
                    policy_now = await current_meeting_policy(publish_service, current_meeting)
                    if strictest(policy, policy_now) != policy:
                        raise MeetingAnalysisUnavailable("Meeting processing policy changed")
                    if (
                        current_transcript["transcript_id"] != current.transcript_id
                        or current_transcript["transcript_version"] != current.transcript_version
                    ):
                        raise MeetingAnalysisUnavailable("Meeting transcript revision changed")
                    with _observe_analysis_stage("publication", analysis_run_id):
                        (
                            published_decisions,
                            published_actions,
                            _unresolved,
                        ) = await publish_service.publish_analysis(
                            current_meeting,
                            analysis,
                            current_transcript["segments"],
                            transcript_version=current.transcript_version,
                            commit=False,
                        )
                    if not await publish_repo.save_analysis_checkpoint(
                        analysis_run_id,
                        fencing_token=fencing_token,
                        key="published_analysis",
                        value=analysis.model_dump(mode="json"),
                    ):
                        raise _StaleAnalysisClaim()
                    completed = await publish_repo.complete_analysis_run(
                        analysis_run_id, fencing_token=fencing_token
                    )
                    if not completed:
                        await publish_db.rollback()
                        return
                    await enqueue_minutes_indexing(publish_db, analysis_run_id)
                    await publish_db.commit()
                    await publish_service.queue_meeting_memory(
                        current_meeting, published_decisions, published_actions
                    )
        except _StaleAnalysisClaim:
            await db.rollback()
            logger.warning("Stale meeting analysis claim run=%s", analysis_run_id)
            return
        except MeetingAnalysisUnavailable as exc:
            await db.rollback()
            logger.warning(
                "Meeting analysis unavailable run=%s error_type=%s",
                analysis_run_id,
                type(exc).__name__,
            )
            await _record_failure(
                run_id=analysis_run_id,
                fencing_token=fencing_token,
                message="Meeting analysis timed out; transcript preserved"
                if _timed_out(exc)
                else "Meeting analysis is unavailable",
                retryable=_retryable(exc)
                and claimed.attempts < settings.MEETING_ANALYSIS_MAX_ATTEMPTS,
            )
        except Exception as exc:
            await db.rollback()
            logger.error(
                "Meeting analysis failed run=%s error_type=%s", analysis_run_id, type(exc).__name__
            )
            await _record_failure(
                run_id=analysis_run_id,
                fencing_token=fencing_token,
                message="Meeting analysis timed out; transcript preserved"
                if isinstance(exc, TimeoutError)
                else "Meeting analysis failed",
                retryable=_retryable(exc)
                and claimed.attempts < settings.MEETING_ANALYSIS_MAX_ATTEMPTS,
            )


async def queue_meeting_analysis(analysis_run_id: str) -> None:
    payload = {"analysis_run_id": analysis_run_id}
    dispatched_task_id = await dispatch_background_job(
        target=analyze_meeting_sync,
        kwargs=payload,
        celery_task=resolve_celery_task("analyze_meeting_task"),
        celery_kwargs=payload,
        queue=settings.CELERY_MEETING_ANALYSIS_QUEUE,
        job_name="meeting-analysis",
        task_id=analysis_run_id,
    )
    logger.info(
        "meeting_analysis_queued",
        extra={
            "event": "meeting_analysis_queued",
            "analysis_run_id": analysis_run_id,
            "task_id": dispatched_task_id,
            "queue": settings.CELERY_MEETING_ANALYSIS_QUEUE,
            "outcome": "dispatched",
        },
    )


def analyze_meeting_sync(*, analysis_run_id: str) -> None:
    run_async_in_sync_context(execute_meeting_analysis_job(analysis_run_id))


def recover_meeting_analysis_jobs_sync(*, limit: int = 100) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker boundary
    from backend.modules.meetings.repository import MeetingsRepository  # noqa: PLC0415

    async def _run() -> None:
        async with SessionLocal() as db:
            repo = MeetingsRepository(db)
            runs = await repo.list_recoverable_analysis_runs(limit=limit)
            logger.log(
                logging.INFO if runs else logging.DEBUG,
                "meeting_analysis_recovery_scan found=%d",
                len(runs),
            )
            run_ids = []
            for run in runs:
                if run.attempts < settings.MEETING_ANALYSIS_MAX_ATTEMPTS:
                    if await repo.reserve_analysis_recovery(run.id):
                        run_ids.append(run.id)
                else:
                    await repo.lock_meeting_for_analysis(run.meeting_id)
                    changed = await repo.fail_exhausted_analysis_run(run.id)
                    latest = await repo.get_latest_analysis_run(run.meeting_id)
                    if changed and latest is not None and latest.id == run.id:
                        meeting = await repo.get_meeting_unscoped(run.meeting_id)
                        if meeting is not None and meeting.status == "processing":
                            meeting.status = "ready"
                            meeting.metadata_json = {
                                **(meeting.metadata_json or {}),
                                "analysis_status": "degraded",
                                "analysis_reason": "Meeting analysis retry budget exhausted",
                            }
            await db.commit()
        for run_id in run_ids:
            try:
                await queue_meeting_analysis(run_id)
            except Exception:
                logger.exception("Meeting analysis recovery dispatch failed run=%s", run_id)

    run_async_in_sync_context(_run())


async def handle_transcript_finalized_event(event) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker boundary
    from backend.modules.meetings.indexing_jobs import enqueue_transcript_indexing  # noqa: PLC0415
    from backend.modules.meetings.service import MeetingsService  # noqa: PLC0415

    payload = event.payload
    async with SessionLocal() as db:
        service = MeetingsService(db)
        await service.handle_transcript_finalized(
            recording_id=str(payload["recording_id"]),
            user_id=str(payload["user_id"]),
            transcript_id=str(payload["transcript_id"]),
        )
        meeting = await service.repo.get_by_recording(
            str(payload["recording_id"]), str(payload["user_id"])
        )
        if meeting is not None and meeting.deleted_at is None:
            await enqueue_transcript_indexing(
                db,
                meeting_id=meeting.id,
                transcript_id=str(payload["transcript_id"]),
                version=int(payload["transcript_version"]),
            )
            await db.commit()
