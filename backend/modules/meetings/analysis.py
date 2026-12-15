"""Policy-aware, token-budgeted meeting extraction and reconciliation."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from time import perf_counter

from backend.core.config import settings
from backend.core.processing_policy import (
    ProcessingPolicy,
    allows_cloud_text,
    provider_is_remote,
    use_policy,
)
from backend.core.tokenization import resolve_generation_token_counter
from backend.modules.ai.contracts import (
    AiMessage,
    AiMessageRole,
    AiProviderRequest,
    AiProviderResponse,
    AiTaskType,
)
from backend.modules.ai.errors import AiProviderError
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.routing import RoutingPolicy
from backend.modules.meetings.analysis_contracts import MeetingAnalysis
from backend.modules.meetings.analysis_prompts import MEETING_EXTRACTION_PROMPT
from backend.modules.meetings.checkpoints import AnalysisCheckpointGateway
from backend.modules.meetings.chunking import chunk_transcript, format_segment
from backend.modules.meetings.evidence import (
    downgrade_unsupported_candidates,
    validate_candidates,
)
from backend.modules.meetings.reconciliation import (
    reconcile_analysis,
    reconcile_with_model,
)
from backend.modules.meetings.reduction import reduce_parts

logger = logging.getLogger(__name__)


class MeetingAnalysisUnavailable(Exception):
    """No policy-compliant model or valid structured output is available."""


def _single_chunk_fast_path(
    parts: list[tuple[int, MeetingAnalysis]], segments: list[dict]
) -> MeetingAnalysis | None:
    if len(parts) != 1:
        return None
    extracted = parts[0][1]
    if len(extracted.decisions) + len(extracted.commitments) > 1:
        return None
    positions = {str(segment["id"]): index for index, segment in enumerate(segments)}
    reconciled = reconcile_analysis(extracted, positions)
    validate_candidates([*reconciled.decisions, *reconciled.commitments], segments)
    # One model pass cannot confirm a high-impact decision or commitment.
    for decision in reconciled.decisions:
        if decision.status == "confirmed":
            decision.status = "unresolved"
    for commitment in reconciled.commitments:
        if commitment.status in {"accepted", "suggested"}:
            commitment.status = "uncertain"
    downgrade_unsupported_candidates(reconciled, segments)
    return reconciled


class MeetingAnalysisService:
    def __init__(  # noqa: PLR0913
        self,
        *,
        gateway: AiModelGateway | AnalysisCheckpointGateway,
        policy: ProcessingPolicy,
        concurrency: int | None = None,
        chunk_tokens: int | None = None,
        overlap_segments: int | None = None,
        max_attempts: int | None = None,
        max_output_tokens: int | None = None,
    ) -> None:
        self.gateway = gateway
        self.policy = policy
        self.concurrency = concurrency or settings.MEETING_ANALYSIS_CONCURRENCY
        self.chunk_tokens = chunk_tokens or settings.MEETING_ANALYSIS_CHUNK_TOKENS
        self.overlap_segments = (
            overlap_segments
            if overlap_segments is not None
            else settings.MEETING_ANALYSIS_OVERLAP_SEGMENTS
        )
        self.max_attempts = max_attempts or settings.MEETING_ANALYSIS_MAX_ATTEMPTS
        self.max_output_tokens = max_output_tokens or settings.MEETING_ANALYSIS_MAX_OUTPUT_TOKENS
        self.provider_key: str | None = None
        self.model_name: str | None = None
        self.context_window: int | None = None
        self.count_tokens: Callable[[str], int] = lambda text: len(text.encode())
        self.total_tokens = 0
        self._usage_lock = asyncio.Lock()

    def _prepare_model(self) -> None:
        with use_policy(self.policy):
            _provider, self.provider_key, self.model_name = self._select_model()
        _encoding, self.count_tokens = resolve_generation_token_counter(
            self.provider_key, self.model_name
        )

    def _input_budget(self) -> int:
        return (
            min(self.chunk_tokens, self.context_window - self.max_output_tokens)
            if self.context_window
            else self.chunk_tokens
        )

    def plan_chunks(self, segments: list[dict]) -> list[list[dict]]:
        if self.model_name is None:
            self._prepare_model()
        overhead = (
            self.count_tokens(
                json.dumps(
                    {
                        "system": MEETING_EXTRACTION_PROMPT,
                        "schema": MeetingAnalysis.model_json_schema(),
                        "formatting": "Meeting date: 2000-01-01",
                    },
                    ensure_ascii=False,
                )
            )
            + 128
        )
        if overhead >= self.chunk_tokens:
            raise MeetingAnalysisUnavailable("Extraction instructions cannot fit the input budget")
        return chunk_transcript(
            segments,
            count_tokens=lambda text: self.count_tokens(json.dumps(text, ensure_ascii=False)),
            max_tokens=self.chunk_tokens - overhead,
            overlap_segments=self.overlap_segments,
        )

    def _select_model(self) -> tuple[object, str, str]:
        if allows_cloud_text(self.policy):
            provider, _spec, model = self.gateway.select(
                AiTaskType.STRUCTURED,
                policy=RoutingPolicy(cost_budget_micros=settings.AI_TENANT_MAX_COST_MICROS),
            )
            self.context_window = getattr(_spec, "context_window", None)
            return provider, provider.key, model
        allowed: set[str] = set()
        for descriptor in self.gateway.providers.descriptors():
            key = descriptor.get("key")
            if not isinstance(key, str) or not descriptor.get("available", True):
                continue
            try:
                provider = self.gateway.providers.get(key)
            except Exception:
                logger.debug("Skipping unavailable AI provider %s", key, exc_info=True)
                continue
            if not provider_is_remote(key, base_url=getattr(provider, "base_url", None)):
                allowed.add(key)
        if not allowed:
            raise MeetingAnalysisUnavailable(
                "No local model is available under the active processing policy"
            )
        try:
            spec = self.gateway.models.route(
                AiTaskType.STRUCTURED,
                policy=RoutingPolicy(
                    allowed_providers=frozenset(allowed),
                    cost_budget_micros=settings.AI_TENANT_MAX_COST_MICROS,
                ),
            )
            provider = self.gateway.providers.get(spec.provider_key)
            self.context_window = getattr(spec, "context_window", None)
        except Exception as exc:
            raise MeetingAnalysisUnavailable(
                "No compliant structured-output model is available"
            ) from exc
        return provider, provider.key, spec.model_id

    @staticmethod
    def _response_json(response: AiProviderResponse) -> dict:
        if response.output_json is not None:
            return response.output_json
        return json.loads(response.output_text)

    async def _extract_chunk(
        self,
        *,
        provider_key: str,
        model: str,
        segments: list[dict],
        meeting_date: date,
    ) -> MeetingAnalysis:
        content = "\n".join(format_segment(segment) for segment in segments)
        request = AiProviderRequest(
            model=model,
            messages=[
                AiMessage(role=AiMessageRole.SYSTEM, content=MEETING_EXTRACTION_PROMPT),
                AiMessage(
                    role=AiMessageRole.USER,
                    content=f"Meeting date: {meeting_date.isoformat()}\n\n{content}",
                ),
            ],
            response_format="json",
            structured_schema=MeetingAnalysis.model_json_schema(),
            max_output_tokens=self.max_output_tokens,
            metadata={"provider_key": provider_key},
        )
        input_size = self.count_tokens(
            json.dumps(
                {
                    "messages": [message.model_dump(mode="json") for message in request.messages],
                    "schema": request.structured_schema,
                },
                ensure_ascii=False,
            )
        )
        if input_size > self.chunk_tokens or (
            self.context_window and input_size + self.max_output_tokens > self.context_window
        ):
            raise MeetingAnalysisUnavailable("Extraction request exceeds the model budget")
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            started = perf_counter()
            try:
                with use_policy(self.policy):
                    response = await self.gateway.generate(request)
                analysis = MeetingAnalysis.model_validate(self._response_json(response))
                validate_candidates([*analysis.decisions, *analysis.commitments], segments)
                async with self._usage_lock:
                    self.total_tokens += response.usage.total_tokens
                    if self.total_tokens > settings.MEETING_ANALYSIS_MAX_TOTAL_TOKENS:
                        raise MeetingAnalysisUnavailable(
                            "Meeting analysis exceeded the total token budget"
                        )
                logger.info(
                    "meeting_extraction_completed",
                    extra={
                        "event": "meeting_extraction_completed",
                        "stage": "extracting",
                        "provider": provider_key,
                        "model": model,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                        "input_tokens": response.usage.input_tokens,
                        "output_tokens": response.usage.output_tokens,
                    },
                )
                with contextlib.suppress(Exception):
                    from backend.core.observability.prometheus_metrics import (  # noqa: PLC0415
                        meeting_analysis_stage_duration_seconds,
                        meeting_analysis_tokens_total,
                    )

                    meeting_analysis_stage_duration_seconds.labels(
                        stage="extracting", outcome="success"
                    ).observe(perf_counter() - started)
                    meeting_analysis_tokens_total.labels(direction="input").inc(
                        response.usage.input_tokens
                    )
                    meeting_analysis_tokens_total.labels(direction="output").inc(
                        response.usage.output_tokens
                    )
                return analysis
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Meeting chunk extraction failed attempt=%s model=%s: %s",
                    attempt,
                    model,
                    type(exc).__name__,
                    extra={
                        "event": "meeting_extraction_failed",
                        "stage": "extracting",
                        "provider": provider_key,
                        "model": model,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                        "error_type": type(exc).__name__,
                        "retry_count": attempt - 1,
                    },
                )
                with contextlib.suppress(Exception):
                    from backend.core.observability.prometheus_metrics import (  # noqa: PLC0415
                        meeting_analysis_stage_duration_seconds,
                    )

                    meeting_analysis_stage_duration_seconds.labels(
                        stage="extracting", outcome="failure"
                    ).observe(perf_counter() - started)
                if not isinstance(exc, AiProviderError) or not exc.retryable:
                    break
        raise MeetingAnalysisUnavailable("Meeting chunk extraction failed") from last_error

    async def analyze(  # noqa: C901
        self,
        segments: list[dict],
        *,
        meeting_date: date,
        cached: dict[int, MeetingAnalysis] | None = None,
        on_chunk: Callable[[int, MeetingAnalysis], Awaitable[None]] | None = None,
    ) -> MeetingAnalysis:
        if not segments:
            raise MeetingAnalysisUnavailable("Meeting analysis requires transcript segments")
        if self.model_name is None:
            self._prepare_model()
        provider_key, model = self.provider_key, self.model_name
        if provider_key is None or model is None:
            raise MeetingAnalysisUnavailable("Meeting analysis model is unavailable")
        chunks = self.plan_chunks(segments)
        planned_tokens = sum(
            self.count_tokens(json.dumps(chunk, ensure_ascii=False)) for chunk in chunks
        )
        if planned_tokens > settings.MEETING_ANALYSIS_MAX_TOTAL_TOKENS:
            raise MeetingAnalysisUnavailable("Meeting analysis input exceeds the total budget")
        cached = cached or {}

        async def extract(index: int, chunk: list[dict]) -> tuple[int, MeetingAnalysis]:
            if index in cached:
                validate_candidates([*cached[index].decisions, *cached[index].commitments], chunk)
                return index, cached[index]
            result = await self._extract_chunk(
                provider_key=provider_key,
                model=model,
                segments=chunk,
                meeting_date=meeting_date,
            )
            if on_chunk is not None:
                await on_chunk(index, result)
            return index, result

        pending = iter(enumerate(chunks))
        parts: list[tuple[int, MeetingAnalysis]] = []

        async def worker() -> None:
            for index, chunk in pending:
                parts.append(await extract(index, chunk))

        tasks = [asyncio.create_task(worker()) for _ in range(min(self.concurrency, len(chunks)))]
        try:
            await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        parts.sort(key=lambda item: item[0])
        fast_result = _single_chunk_fast_path(parts, segments)
        if fast_result is not None:
            return fast_result
        try:
            with use_policy(self.policy):
                merged = await reduce_parts(
                    [part for _index, part in parts],
                    gateway=self.gateway,
                    model=model,
                    provider_key=provider_key,
                    segments=segments,
                    max_tokens=self._input_budget(),
                    max_output_tokens=self.max_output_tokens,
                    count_tokens=self.count_tokens,
                )
        except Exception as exc:
            raise MeetingAnalysisUnavailable(
                "Meeting reduction could not preserve all evidence within budget"
            ) from exc
        positions = {str(segment["id"]): index for index, segment in enumerate(segments)}
        reconciled = reconcile_analysis(merged, positions)
        try:
            with use_policy(self.policy):
                reconciled = await reconcile_with_model(
                    gateway=self.gateway,
                    model=model,
                    provider_key=provider_key,
                    analysis=reconciled,
                    positions=positions,
                    count_tokens=self.count_tokens,
                    max_tokens=self._input_budget(),
                    max_output_tokens=self.max_output_tokens,
                    segments=segments,
                )
                validate_candidates([*reconciled.decisions, *reconciled.commitments], segments)
        except Exception:
            logger.warning("Meeting reconciliation unavailable; preserving review-only candidates")
            reconciled = reconcile_analysis(merged, positions)
            reconciled.decisions = [
                item.model_copy(update={"status": "unresolved"})
                if item.status == "confirmed"
                else item
                for item in reconciled.decisions
            ]
            reconciled.commitments = [
                item.model_copy(update={"status": "uncertain"})
                if item.status in {"accepted", "suggested"}
                else item
                for item in reconciled.commitments
            ]
        downgrade_unsupported_candidates(reconciled, segments)
        return reconciled
