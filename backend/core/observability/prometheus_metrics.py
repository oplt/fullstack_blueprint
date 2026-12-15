"""Prometheus metric definitions for the FastAPI backend."""

from prometheus_client import Counter, Gauge, Histogram

http_requests_total = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "route", "status_code"],
)

http_request_duration_seconds = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
)

http_exceptions_total = Counter(
    "http_exceptions_total",
    "Total unhandled HTTP exceptions",
    ["method", "route", "exception_type"],
)

frontend_page_views_total = Counter(
    "frontend_page_views_total",
    "Frontend page views received by the API",
    ["route"],
)
frontend_errors_total = Counter(
    "frontend_errors_total",
    "Frontend JavaScript errors received by the API",
    ["kind", "route"],
)
frontend_web_vital_value = Histogram(
    "frontend_web_vital_value",
    "Frontend Web Vital values as reported by the browser",
    ["metric", "rating", "route"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 25, 100, 250, 500, 1000, 2500, 5000),
)

database_pool_checked_out = Gauge(
    "database_pool_checked_out_connections",
    "SQLAlchemy connections currently checked out from the process pool",
    ["role"],
)
database_pool_size = Gauge(
    "database_pool_size",
    "Configured SQLAlchemy pool size (steady-state connections)",
    ["role"],
)
database_pool_overflow = Gauge(
    "database_pool_overflow",
    "Current SQLAlchemy pool overflow connections in use",
    ["role"],
)
database_pool_saturation = Gauge(
    "database_pool_saturation_ratio",
    "Checked-out connections divided by (pool_size + max_overflow)",
    ["role"],
)
database_pool_wait_seconds = Histogram(
    "database_pool_wait_seconds",
    "Observed SQLAlchemy connection checkout wait time",
    ["role"],
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
)
database_pool_timeouts_total = Counter(
    "database_pool_timeouts_total",
    "SQLAlchemy pool checkout timeouts",
    ["role"],
)
database_pool_connection_failures_total = Counter(
    "database_pool_connection_failures_total",
    "SQLAlchemy pool connection acquisition or invalidation failures",
    ["role", "reason"],
)
database_session_duration_seconds = Histogram(
    "database_session_duration_seconds",
    "Async SQLAlchemy session lifetime",
    ["role"],
)
database_query_duration_seconds = Histogram(
    "database_query_duration_seconds",
    "SQLAlchemy cursor execute duration (sync driver)",
    ["role"],
    buckets=(0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)
database_request_query_count = Histogram(
    "database_request_query_count",
    "SQL statements executed during one API request",
    ["role", "route"],
    buckets=(0, 1, 2, 5, 10, 20, 50, 100, 250, 500),
)
database_connection_hold_seconds = Histogram(
    "database_connection_hold_seconds",
    "Time a SQLAlchemy connection remains checked out",
    ["role", "route"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
)

# Cache and worker observability
worker_task_queue_delay_seconds = Histogram(
    "worker_task_queue_delay_seconds",
    "Delay between Celery enqueue and task start",
    ["task"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0, 300.0),
)
worker_task_duration_seconds = Histogram(
    "worker_task_duration_seconds",
    "Celery task execution duration",
    ["task", "state"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0, 300.0, 900.0),
)
meeting_analysis_stage_duration_seconds = Histogram(
    "meeting_analysis_stage_duration_seconds",
    "Meeting analysis stage execution duration",
    ["stage", "outcome"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0, 180.0, 360.0),
)
meeting_analysis_tokens_total = Counter(
    "meeting_analysis_tokens_total",
    "Tokens consumed during meeting analysis extraction",
    ["direction"],
)
worker_tasks_total = Counter(
    "worker_tasks_total",
    "Celery tasks completed",
    ["task", "state"],
)
worker_task_retries_total = Counter(
    "worker_task_retries_total",
    "Celery task retries",
    ["task"],
)
worker_queue_depth = Gauge(
    "worker_queue_depth",
    "Approximate messages waiting in a Celery queue",
    ["queue"],
)
speech_job_outcomes_total = Counter(
    "speech_job_outcomes_total",
    "Durable speech job outcomes",
    ["outcome"],
)
speech_dispatch_failures_total = Counter(
    "speech_dispatch_failures_total", "Speech job dispatch failures"
)
speech_recovered_jobs_total = Counter(
    "speech_recovered_jobs_total", "Speech jobs redispatched by recovery"
)
speech_exhausted_jobs_total = Counter(
    "speech_exhausted_jobs_total", "Speech jobs with exhausted retry budgets"
)
speech_realtime_factor = Histogram(
    "speech_realtime_factor",
    "Speech processing time divided by decoded audio duration",
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 16, 32),
)
webhook_delivery_failures_total = Counter(
    "webhook_delivery_failures_total",
    "Webhook delivery attempts that did not succeed",
)

# Speech-to-text (no user, transcript, or filename labels).
stt_requests_total = Counter(
    "stt_requests_total",
    "Speech transcription requests",
    ["status"],
)
stt_request_duration_seconds = Histogram(
    "stt_request_duration_seconds",
    "End-to-end speech transcription duration",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
stt_provider_duration_seconds = Histogram(
    "stt_provider_duration_seconds",
    "Speech provider request duration",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
)
stt_audio_duration_seconds = Histogram(
    "stt_audio_duration_seconds",
    "Validated audio duration per transcription",
    buckets=(0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 45.0, 60.0),
)
stt_audio_size_bytes = Histogram(
    "stt_audio_size_bytes",
    "Uploaded audio size in bytes",
    buckets=(16_384, 65_536, 262_144, 1_048_576, 2_097_152, 5_242_880),
)
stt_active_requests = Gauge(
    "stt_active_requests",
    "Speech transcriptions currently processing",
)
stt_errors_total = Counter(
    "stt_errors_total",
    "Speech transcription errors by application status code",
    ["kind"],
)
