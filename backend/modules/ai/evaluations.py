from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from typing import Any, Literal
from uuid import uuid4

from fastapi import HTTPException

from backend.core.config import settings
from backend.core.pagination import DEFAULT_PAGE_LIMIT
from backend.modules.ai.errors import AiProviderError
from backend.modules.ai.models import AiEvaluationRun
from backend.modules.ai.repository import AiRepository
from backend.modules.ai.runs import AiRunService, ResolvedPrompt
from backend.modules.ai.service import AiBaseService
from backend.modules.identity.models import User
from backend.modules.identity.repository import IdentityRepository

_EVALUATION_KEYSET_PAGE = 200
_EVALUATION_PERSIST_BATCH = 200


@dataclass(frozen=True, slots=True)
class _EvaluationCaseResult:
    case_id: str
    ai_run_id: str
    score: float
    passed: bool
    notes: str
    execution_issue: Literal["errored", "cancelled"] | None = None


@dataclass(frozen=True, slots=True)
class _EvaluationCaseSnapshot:
    """Immutable case payload detached from the ORM session.

    Workers run in separate sessions/tasks, so they must not touch ORM objects
    owned by the coordinator session.
    """

    id: str
    input_variables_json: dict
    retrieval_query: str | None
    document_ids_json: list[str]
    expected_chunk_ids_json: list[str]
    expected_output_text: str | None
    expected_output_json: dict | None


async def _load_case_page(
    dataset_id: str, after: tuple[datetime, str] | None
) -> tuple[list[_EvaluationCaseSnapshot], tuple[datetime, str] | None]:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker session factory

    async with SessionLocal() as db:
        rows = await AiRepository(db).list_dataset_cases_keyset(
            dataset_id, limit=_EVALUATION_KEYSET_PAGE, after=after
        )
        snapshots = [
            _EvaluationCaseSnapshot(
                id=case.id,
                input_variables_json=case.input_variables_json,
                retrieval_query=case.retrieval_query,
                document_ids_json=case.document_ids_json,
                expected_chunk_ids_json=case.expected_chunk_ids_json,
                expected_output_text=case.expected_output_text,
                expected_output_json=case.expected_output_json,
            )
            for case in rows
        ]
        cursor = (
            (rows[-1].created_at, rows[-1].id) if len(rows) == _EVALUATION_KEYSET_PAGE else None
        )
        return snapshots, cursor


async def _commit_results(
    run_id: str, batch: list[_EvaluationCaseResult], pending: dict[str, _EvaluationCaseResult]
) -> None:
    from backend.core.db.session import SessionLocal  # noqa: PLC0415 - worker session factory

    items = [
        {
            "evaluation_run_id": run_id,
            "evaluation_case_id": result.case_id,
            "ai_run_id": result.ai_run_id,
            "score": result.score,
            "passed": result.passed,
            "notes": result.notes,
            "execution_issue": result.execution_issue,
        }
        for result in batch
    ]
    async with SessionLocal() as db:
        await AiRepository(db).create_evaluation_run_items_batch(items)
        await db.commit()
    for result in batch:
        del pending[result.case_id]


async def _persist_evaluation_results(
    results: asyncio.Queue[_EvaluationCaseResult | None],
    evaluation_run_id: str,
    pending: dict[str, _EvaluationCaseResult],
) -> None:
    batch: list[_EvaluationCaseResult] = []
    while True:
        result = await results.get()
        if result is not None:
            batch.append(result)
        if batch and (len(batch) == _EVALUATION_PERSIST_BATCH or result is None):
            await _commit_results(evaluation_run_id, batch, pending)
            batch.clear()
        if result is None:
            return


def score_evaluation_case(
    output_text: str | None,
    output_json: dict | None,
    retrieved_chunk_ids: list[str],
    case,
) -> tuple[float, bool, str]:
    output_score, output_passed, output_note = _score_expected_output(
        output_text, output_json, case
    )
    expected_chunks = set(case.expected_chunk_ids_json or [])
    if not expected_chunks:
        return output_score, output_passed, output_note
    citation_hit_rate = len(expected_chunks & set(retrieved_chunk_ids)) / len(expected_chunks)
    has_expected_output = case.expected_output_json is not None or bool(
        (case.expected_output_text or "").strip()
    )
    score = (
        (output_score * 0.7) + (citation_hit_rate * 0.3)
        if has_expected_output
        else citation_hit_rate
    )
    passed = citation_hit_rate == 1.0 and (output_passed if has_expected_output else True)
    return round(score, 4), passed, f"{output_note}; citation hit rate {citation_hit_rate:.2f}"


def _score_expected_output(
    output_text: str | None,
    output_json: dict | None,
    case,
) -> tuple[float, bool, str]:
    if case.expected_output_json is not None:
        passed = output_json == case.expected_output_json
        return (1.0 if passed else 0.0, passed, "JSON exact match")
    expected_text = (case.expected_output_text or "").strip()
    actual_text = (output_text or "").strip()
    if expected_text:
        passed = expected_text.lower() == actual_text.lower()
        if passed:
            return 1.0, True, "Exact text match"
        partial = 1.0 if expected_text.lower() in actual_text.lower() else 0.0
        return partial, partial >= 1.0, "Substring text comparison"
    return 0.0, False, "No expected output defined"


logger = logging.getLogger(__name__)


class AiEvaluationService(AiBaseService):
    async def list_datasets(
        self,
        user: User,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ):
        return await self.repo.list_datasets_for_user(user.id, limit=limit, offset=offset)

    async def create_dataset(self, user: User, name: str, description: str | None):
        dataset = await self.repo.create_dataset(
            user_id=user.id, name=name, description=description
        )
        await self.db.commit()
        await self.db.refresh(dataset)
        return dataset

    async def update_dataset(self, user: User, dataset_id: str, updates: dict[str, Any]):
        dataset = await self.repo.get_dataset_for_user(user.id, dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Evaluation dataset not found")
        for field, value in updates.items():
            setattr(dataset, field, value)
        await self.db.commit()
        await self.db.refresh(dataset)
        return dataset

    async def list_dataset_cases(
        self,
        user: User,
        dataset_id: str,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ):
        dataset = await self.repo.get_dataset_for_user(user.id, dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Evaluation dataset not found")
        return await self.repo.list_dataset_cases(dataset.id, limit=limit, offset=offset)

    async def create_dataset_case(self, user: User, dataset_id: str, payload: dict[str, Any]):
        dataset = await self.repo.get_dataset_for_user(user.id, dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Evaluation dataset not found")
        case = await self.repo.create_dataset_case(
            dataset_id=dataset.id,
            input_variables_json=payload["input_variables"],
            retrieval_query=payload["retrieval_query"],
            document_ids_json=payload["document_ids"],
            expected_chunk_ids_json=payload["expected_chunk_ids"],
            expected_output_text=payload["expected_output_text"],
            expected_output_json=payload["expected_output_json"],
            notes=payload["notes"],
        )
        await self.db.commit()
        await self.db.refresh(case)
        return case

    async def _execute_evaluation_case(
        self,
        *,
        prompt: ResolvedPrompt,
        dataset_id: str,
        case: _EvaluationCaseSnapshot,
        ai_run_id: str,
    ) -> _EvaluationCaseResult:
        from backend.core.db.session import SessionLocal  # noqa: PLC0415 - avoids import cycle

        async with SessionLocal() as db:
            case_service = AiRunService(db)
            ai_run = await case_service.run_resolved_prompt(
                prompt,
                run_id=ai_run_id,
                variables=case.input_variables_json,
                retrieval_query=case.retrieval_query,
                document_ids=case.document_ids_json,
                top_k=max(4, len(case.expected_chunk_ids_json)),
                review_required=False,
                evaluation_dataset_id=dataset_id,
                evaluation_case_id=case.id,
            )
            score, passed, notes = self._score_evaluation_case(
                ai_run.output_text,
                ai_run.output_json,
                ai_run.retrieved_chunk_ids_json,
                case,
            )
            return _EvaluationCaseResult(
                case_id=case.id,
                ai_run_id=ai_run.id,
                score=score,
                passed=passed,
                notes=notes,
            )

    async def queue_evaluation(
        self, user: User, dataset_id: str, prompt_version_id: str
    ) -> AiEvaluationRun:
        dataset = await self.repo.get_dataset_for_user(user.id, dataset_id)
        if not dataset:
            raise HTTPException(status_code=404, detail="Evaluation dataset not found")
        version = await self.repo.get_prompt_version(prompt_version_id)
        if not version:
            raise HTTPException(status_code=404, detail="Prompt version not found")
        template = await self.repo.get_prompt_template_for_user(user.id, version.prompt_template_id)
        if not template:
            raise HTTPException(status_code=404, detail="Prompt template not found")

        total_cases = await self.repo.count_dataset_cases(dataset.id)
        evaluation_run = await self.repo.create_evaluation_run(
            dataset_id=dataset.id,
            prompt_version_id=version.id,
            user_id=user.id,
            status="queued",
            total_cases=total_cases,
            passed_cases=0,
            average_score=0,
        )
        evaluation_run_id = evaluation_run.id
        user_id = user.id
        await self.db.commit()

        from backend.modules.ai.jobs import queue_evaluation_run  # noqa: PLC0415 - avoids import cycle

        try:
            await queue_evaluation_run(
                evaluation_run_id=evaluation_run_id,
                user_id=user_id,
                dataset_id=dataset_id,
                prompt_version_id=prompt_version_id,
            )
        except Exception:
            # The run was already committed as "queued"; a broker failure must
            # not leave it stuck. Mark it failed and surface the error.
            logger.exception("Failed to dispatch evaluation run %s", evaluation_run_id)
            await self.repo.mark_evaluation_run_failed(evaluation_run_id)
            await self.db.commit()
            raise
        return evaluation_run

    async def execute_evaluation_run(
        self,
        *,
        evaluation_run_id: str,
        user_id: str,
        dataset_id: str,
        prompt_version_id: str,
    ) -> None:
        claimed = False
        try:
            user = await IdentityRepository(self.db).get_user_by_id(user_id)
            if not user:
                await self._end_evaluation_run(
                    evaluation_run_id, notes="User not found for evaluation run"
                )
                return

            dataset = await self.repo.get_dataset_for_user(user_id, dataset_id)
            if not dataset:
                await self._end_evaluation_run(
                    evaluation_run_id, notes="Evaluation dataset not found"
                )
                return
            version = await self.repo.get_prompt_version(prompt_version_id)
            if not version:
                await self._end_evaluation_run(evaluation_run_id, notes="Prompt version not found")
                return
            template = await self.repo.get_prompt_template_for_user(
                user_id, version.prompt_template_id
            )
            if not template:
                await self._end_evaluation_run(evaluation_run_id, notes="Prompt template not found")
                return

            prompt = ResolvedPrompt.from_version(template, version)

            # Atomic claim: only one worker may transition queued -> running, so
            # duplicate Celery deliveries cannot execute the same run twice.
            claimed = await self.repo.claim_evaluation_run(evaluation_run_id)
            if not claimed:
                logger.info(
                    "Evaluation run %s already claimed/executed; skipping",
                    evaluation_run_id,
                )
                return
            await self.db.commit()

            evaluation_run = await self.repo.get_evaluation_run_by_id(evaluation_run_id)
            if evaluation_run is None:
                return
            evaluation_run.total_cases = await self.repo.count_dataset_cases(dataset_id)
            await self.db.commit()

            await self._run_evaluation_cases(
                prompt=prompt,
                dataset_id=dataset_id,
                evaluation_run_id=evaluation_run_id,
            )
        except asyncio.CancelledError:
            if claimed:
                await self._end_evaluation_run(evaluation_run_id, status="cancelled")
            raise
        except Exception:
            logger.exception("AI evaluation run %s failed", evaluation_run_id)
            await self._end_evaluation_run(evaluation_run_id)
            raise

    async def _run_evaluation_cases(  # noqa: C901 - bounded worker pool
        self,
        *,
        prompt: ResolvedPrompt,
        dataset_id: str,
        evaluation_run_id: str,
    ) -> None:
        concurrency = max(1, settings.AI_EVALUATION_CONCURRENCY)
        case_queue: asyncio.Queue[_EvaluationCaseSnapshot | None] = asyncio.Queue(
            maxsize=concurrency * 2
        )
        result_queue: asyncio.Queue[_EvaluationCaseResult | None] = asyncio.Queue(
            maxsize=_EVALUATION_PERSIST_BATCH
        )

        # References only to uncommitted attempts (workers + queue + one batch).
        pending: dict[str, _EvaluationCaseResult] = {}

        async def _produce() -> None:
            after: tuple[datetime, str] | None = None
            while True:
                cases, after = await _load_case_page(dataset_id, after)
                for case in cases:
                    await case_queue.put(case)
                if after is None:
                    break
            for _ in range(concurrency):
                await case_queue.put(None)

        async def _worker() -> None:
            while True:
                case = await case_queue.get()
                try:
                    if case is None:
                        return
                    ai_run_id = str(uuid4())
                    try:
                        result = await self._execute_evaluation_case(
                            prompt=prompt, dataset_id=dataset_id, case=case, ai_run_id=ai_run_id
                        )
                    except asyncio.CancelledError:
                        pending[case.id] = _EvaluationCaseResult(
                            case.id, ai_run_id, 0.0, False, "Execution interrupted", "cancelled"
                        )
                        raise
                    except Exception as exc:
                        provider = exc if isinstance(exc, AiProviderError) else exc.__cause__
                        notes = (
                            f"Provider error ({provider.kind.value})"
                            if isinstance(provider, AiProviderError)
                            else "Case execution failed"
                        )
                        logger.warning(
                            "Evaluation %s case %s: %s", evaluation_run_id, case.id, notes
                        )
                        result = _EvaluationCaseResult(
                            case.id, ai_run_id, 0.0, False, notes, "errored"
                        )
                    pending[case.id] = result
                    await result_queue.put(result)
                finally:
                    case_queue.task_done()

        try:
            async with asyncio.TaskGroup() as tg:
                tg.create_task(
                    _persist_evaluation_results(result_queue, evaluation_run_id, pending)
                )
                tg.create_task(_produce())
                workers = [tg.create_task(_worker()) for _ in range(concurrency)]
                for worker in workers:
                    await worker
                await result_queue.put(None)
        except (Exception, asyncio.CancelledError):
            # All tasks have stopped. Flush finished and interrupted attempts,
            # including a batch whose commit acknowledgement was interrupted.
            while pending:
                batch = list(islice(pending.values(), _EVALUATION_PERSIST_BATCH))
                await _commit_results(evaluation_run_id, batch, pending)
            raise

        await self._end_evaluation_run(evaluation_run_id, status="completed")

    async def _end_evaluation_run(
        self, evaluation_run_id: str, *, status: str = "failed", notes: str | None = None
    ) -> None:
        if notes:
            logger.error("Evaluation run %s failed: %s", evaluation_run_id, notes)
        await self.db.rollback()
        run = await self.repo.get_evaluation_run_by_id(evaluation_run_id)
        if run is None or run.status not in ("queued", "running"):
            return
        if status == "completed" and run.errored_cases:
            status = "partially_failed" if run.successful_cases else "failed"
        run.status = status
        run.average_score = round(run.average_score, 4)
        run.completed_at = datetime.now(UTC)
        await self.db.commit()

    def _score_evaluation_case(
        self,
        output_text: str | None,
        output_json: dict | None,
        retrieved_chunk_ids: list[str],
        case,
    ) -> tuple[float, bool, str]:
        return score_evaluation_case(output_text, output_json, retrieved_chunk_ids, case)

    async def list_evaluation_runs(
        self,
        user: User,
        *,
        limit: int = DEFAULT_PAGE_LIMIT,
        offset: int = 0,
    ):
        return await self.repo.list_evaluation_runs_for_user(user.id, limit=limit, offset=offset)
