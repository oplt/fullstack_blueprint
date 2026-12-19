"""Small, process-local reliability primitives used by provider adapters."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from time import monotonic
from typing import TypeVar

from backend.core.config import settings
from backend.modules.ai.errors import AiErrorKind, AiProviderError

T = TypeVar("T")
logger = logging.getLogger(__name__)


@contextmanager
def _observe_provider_call(
    provider_key: str, *, model: str, stage: str, timing: dict[str, float]
) -> Iterator[None]:
    """Record adapter outcomes even when application services handle the error."""
    started = monotonic()
    fields = {
        "event": "provider_call_complete",
        "operation": "ai_provider",
        "provider": provider_key,
        "model": model,
        "stage": stage,
    }
    try:
        yield
    except (Exception, asyncio.CancelledError) as exc:
        kind = exc.kind if isinstance(exc, AiProviderError) else None
        if isinstance(exc, asyncio.CancelledError) or kind == AiErrorKind.CANCELLED:
            level, outcome = logging.INFO, "cancelled"
        elif kind in {AiErrorKind.INVALID_REQUEST, AiErrorKind.BUDGET_EXCEEDED}:
            level, outcome = logging.DEBUG, "rejected"
        elif kind in {AiErrorKind.RATE_LIMIT, AiErrorKind.CIRCUIT_OPEN}:
            level, outcome = logging.WARNING, "failure"
        else:
            level, outcome = logging.ERROR, "failure"
        logger.log(
            level,
            "provider_call_complete",
            extra={
                **fields,
                **timing,
                "outcome": outcome,
                "duration_ms": round((monotonic() - started) * 1000, 2),
                "error_type": type(exc).__name__,
                "error_kind": kind.value if kind else None,
                "retry_count": max(0, exc.attempt - 1) if isinstance(exc, AiProviderError) else 0,
            },
        )
        raise
    else:
        duration = round((monotonic() - started) * 1000, 2)
        logger.log(
            logging.WARNING if duration >= settings.SLOW_EXTERNAL_CALL_MS else logging.DEBUG,
            "provider_call_complete",
            extra={**fields, **timing, "outcome": "success", "duration_ms": duration},
        )


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_seconds: float = 0.25
    max_delay_seconds: float = 8.0

    async def run(self, operation: Callable[[], Awaitable[T]]) -> T:
        last_error: AiProviderError | None = None
        for attempt in range(1, max(1, self.max_attempts) + 1):
            try:
                return await operation()
            except AiProviderError as exc:
                if not exc.retryable or attempt >= self.max_attempts:
                    exc.attempt = attempt
                    raise
                last_error = exc
                logger.warning(
                    "provider_retry",
                    extra={
                        "event": "provider_retry",
                        "operation": "ai_provider",
                        "provider": exc.provider_key,
                        "outcome": "retry",
                        "error_kind": exc.kind.value,
                        "retry_count": attempt,
                    },
                )
                await asyncio.sleep(
                    min(self.max_delay_seconds, self.base_delay_seconds * (2 ** (attempt - 1)))
                )
        if last_error is None:
            raise RuntimeError("Retry policy ended without a result or error")
        raise last_error


class CircuitBreaker:
    def __init__(self, *, failure_threshold: int = 5, cooldown_seconds: float = 30.0) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self._failures: defaultdict[str, int] = defaultdict(int)
        self._opened_at: dict[str, float] = {}

    def allow(self, key: str) -> bool:
        opened_at = self._opened_at.get(key)
        return opened_at is None or monotonic() - opened_at >= self.cooldown_seconds

    def record_success(self, key: str) -> None:
        self._failures.pop(key, None)
        self._opened_at.pop(key, None)

    def record_failure(self, key: str) -> None:
        self._failures[key] += 1
        if self._failures[key] >= self.failure_threshold:
            self._opened_at[key] = monotonic()

    def record_provider_error(self, key: str, error: AiProviderError) -> None:
        if error.kind not in {
            AiErrorKind.INVALID_REQUEST,
            AiErrorKind.BUDGET_EXCEEDED,
            AiErrorKind.CANCELLED,
            AiErrorKind.CIRCUIT_OPEN,
        }:
            self.record_failure(key)

    def ensure_allowed(self, key: str, *, provider_key: str) -> None:
        if not self.allow(key):
            raise AiProviderError(
                "Provider temporarily unavailable",
                kind=AiErrorKind.CIRCUIT_OPEN,
                provider_key=provider_key,
                retryable=True,
            )


class ProviderConcurrency:
    def __init__(self, limit: int = 16) -> None:
        self._semaphore = asyncio.Semaphore(max(1, limit))

    async def acquire(self) -> None:
        await self._semaphore.acquire()

    def release(self) -> None:
        self._semaphore.release()

    async def run(self, operation: Callable[[], Awaitable[T]]) -> T:
        async with self._semaphore:
            return await operation()


_breakers = CircuitBreaker(
    failure_threshold=settings.AI_CIRCUIT_BREAKER_FAILURE_THRESHOLD,
    cooldown_seconds=settings.AI_CIRCUIT_BREAKER_COOLDOWN_SECONDS,
)
_concurrency = ProviderConcurrency(settings.AI_MAX_CONCURRENT_REQUESTS)


async def execute_provider_call[T](  # noqa: PLR0913 - explicit reliability controls
    *,
    provider_key: str,
    model: str,
    operation: Callable[[], Awaitable[T]],
    timeout_seconds: float | None = None,
    retry_attempts: int | None = None,
    queue_timeout_seconds: float | None = None,
    stage: str = "generation",
) -> T:
    timing: dict[str, float] = {}
    with _observe_provider_call(provider_key, model=model, stage=stage, timing=timing):
        breaker_key = f"{provider_key}:{model}"
        _breakers.ensure_allowed(breaker_key, provider_key=provider_key)
        attempts = (
            settings.AI_RETRY_MAX_ATTEMPTS if retry_attempts is None else max(1, retry_attempts)
        )

        async def guarded() -> T:
            try:
                async with asyncio.timeout(timeout_seconds or settings.AI_REQUEST_TIMEOUT_SECONDS):
                    result = await RetryPolicy(attempts).run(operation)
            except asyncio.CancelledError:
                # Preserve cancellation so enclosing asyncio deadlines can translate
                # their own cancellation into TimeoutError and durable jobs can retry.
                raise
            except TimeoutError as exc:
                _breakers.record_failure(breaker_key)
                raise AiProviderError(
                    "AI provider request timed out",
                    kind=AiErrorKind.TIMEOUT,
                    provider_key=provider_key,
                    retryable=True,
                ) from exc
            except AiProviderError as exc:
                _breakers.record_provider_error(breaker_key, exc)
                raise
            else:
                _breakers.record_success(breaker_key)
                return result

        queued_at = monotonic()
        try:
            async with asyncio.timeout(
                queue_timeout_seconds or settings.AI_PROVIDER_QUEUE_TIMEOUT_SECONDS
            ):
                await _concurrency.acquire()
        except TimeoutError as exc:
            timing["queue_wait_ms"] = round((monotonic() - queued_at) * 1000, 2)
            raise AiProviderError(
                "AI provider is busy",
                kind=AiErrorKind.RATE_LIMIT,
                provider_key=provider_key,
                retryable=False,
            ) from exc

        timing["queue_wait_ms"] = round((monotonic() - queued_at) * 1000, 2)
        try:
            return await guarded()
        finally:
            _concurrency.release()


def redact_text(value: str, *, max_chars: int = 2000) -> str:
    """Return a bounded operational string without prompt contents by default."""

    if len(value) <= max_chars:
        return value
    return f"{value[:max_chars]}…"


@asynccontextmanager
async def provider_stream_guard(
    *, provider_key: str, model: str, stage: str = "generation"
) -> AsyncIterator[Callable[[], None]]:
    """Apply shared concurrency and circuit-breaker limits to streaming calls.

    Streaming is never retried automatically because text may already have
    reached the client.
    """
    timing: dict[str, float] = {}
    started = monotonic()

    def mark_first_token() -> None:
        if "time_to_first_token_ms" not in timing:
            timing["time_to_first_token_ms"] = round((monotonic() - started) * 1000, 2)

    with _observe_provider_call(provider_key, model=model, stage=stage, timing=timing):
        breaker_key = f"{provider_key}:{model}"
        _breakers.ensure_allowed(breaker_key, provider_key=provider_key)
        queued_at = monotonic()
        try:
            async with asyncio.timeout(settings.AI_PROVIDER_QUEUE_TIMEOUT_SECONDS):
                await _concurrency.acquire()
        except TimeoutError as exc:
            timing["queue_wait_ms"] = round((monotonic() - queued_at) * 1000, 2)
            raise AiProviderError(
                "AI provider is busy",
                kind=AiErrorKind.RATE_LIMIT,
                provider_key=provider_key,
                retryable=False,
            ) from exc
        timing["queue_wait_ms"] = round((monotonic() - queued_at) * 1000, 2)
        try:
            yield mark_first_token
        except AiProviderError as exc:
            _breakers.record_provider_error(breaker_key, exc)
            raise
        except Exception:
            _breakers.record_failure(breaker_key)
            raise
        else:
            _breakers.record_success(breaker_key)
        finally:
            _concurrency.release()
