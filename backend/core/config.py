import json
import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
MAX_LOG_RETENTION_DAYS = 365
MIN_JWT_SECRET_LENGTH = 32
MIN_JWT_SECRET_UNIQUE_CHARACTERS = 8
MIN_MESSAGING_CREDENTIAL_KEY_LENGTH = 32
MAX_ACCESS_TOKEN_EXPIRE_MINUTES = 30
MAX_REFRESH_TOKEN_EXPIRE_DAYS = 30


def _is_weak_jwt_secret(value: str) -> bool:
    normalized = value.strip().lower()
    return (
        len(value.strip()) < MIN_JWT_SECRET_LENGTH
        or len(set(value.strip())) < MIN_JWT_SECRET_UNIQUE_CHARACTERS
        or normalized in {"replace-me", "changeme", "secret"}
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
        env_ignore_empty=True,
    )
    APP_NAME: str = "Fullstack Blueprint"
    APP_ENV: str = "dev"
    # Containerized deployments must listen on the container interface.
    APP_HOST: str = "0.0.0.0"  # noqa: S104
    APP_PORT: int = 8000
    LOG_LEVEL: str = "INFO"
    LOG_TO_CONSOLE: bool = True
    LOG_TO_FILE: bool = True
    LOG_FILE_PATH: str = "logs/logs.txt"
    LOG_RETENTION_DAYS: int = 14
    LOG_FORMAT: str = "text"
    MAX_REQUEST_BODY_BYTES: int = 10 * 1024 * 1024
    SLOW_REQUEST_MS: int = 1000
    SLOW_JOB_MS: int = 5000
    SLOW_EXTERNAL_CALL_MS: int = 3000
    CORE_DOMAIN_SINGULAR: str = "Project"
    CORE_DOMAIN_PLURAL: str = "Projects"

    DATABASE_URL: str
    # SQLAlchemy async connection pool (API process).
    # With PgBouncer (transaction pooling), keep these modest and prefer
    # DB_POOL_RECYCLE below server idle timeouts; see docs/runbooks/postgres-pgbouncer.md.
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800
    # Per Celery worker *process* pool. Keep small: total connections ≈
    # worker_processes x (DB_WORKER_POOL_SIZE + DB_WORKER_MAX_OVERFLOW).
    DB_WORKER_POOL_SIZE: int = 2
    DB_WORKER_MAX_OVERFLOW: int = 2
    DB_WORKER_POOL_TIMEOUT: int = 30
    DB_WORKER_POOL_RECYCLE: int = 1800
    # Aggregate connection budget validation. These describe the deployment so
    # pool sizing can be checked without guessing replica counts.
    DB_MAX_CONNECTIONS_BUDGET: int = Field(default=100, ge=1)
    API_INSTANCE_COUNT: int = Field(default=1, ge=1)
    CELERY_WORKER_INSTANCE_COUNT: int = Field(default=1, ge=1)
    MESSAGING_WORKER_INSTANCE_COUNT: int = Field(default=1, ge=0)
    DB_RESERVED_CONNECTIONS: int = Field(default=5, ge=0)
    REDIS_URL: str
    CACHE_ENABLED: bool = True
    CACHE_EMBEDDING_TTL_SECONDS: int = 600
    CACHE_EMBEDDING_MAX_TEXT_CHARS: int = 4000
    # Max in-process single-flight locks for identical embedding misses.
    CACHE_EMBEDDING_FLIGHT_LOCKS_MAX: int = 1024
    CACHE_RETRIEVAL_TTL_SECONDS: int = 180
    RAG_RETRIEVAL_CACHE_ARTIFACT_VERSION: str = "v2"
    CACHE_SETTINGS_TTL_SECONDS: int = 60
    CACHE_OBSERVABILITY_STATUS_TTL_SECONDS: int = 30
    CACHE_MEMORY_SEARCH_TTL_SECONDS: int = 60
    CACHE_QUERY_EMBEDDING_TTL_SECONDS: int = 3600
    CACHE_USER_PROFILE_TTL_SECONDS: int = 90
    CACHE_PROJECT_LIST_TTL_SECONDS: int = 30
    CACHE_CALENDAR_TTL_SECONDS: int = 60
    CACHE_USER_DIRECTORY_TTL_SECONDS: int = 60
    CELERY_BROKER_URL: str = ""
    CELERY_RESULT_BACKEND: str = ""
    CELERY_TASK_ALWAYS_EAGER: bool = False
    CELERY_TASK_EVENTS_ENABLED: bool = False
    CELERY_TASK_DEFAULT_QUEUE: str = "default"
    CELERY_EMAIL_QUEUE: str = "email"
    CELERY_MAINTENANCE_QUEUE: str = "maintenance"
    CELERY_RAG_QUEUE: str = "rag"
    CELERY_AI_BATCH_QUEUE: str = "ai-batch"
    CELERY_SPEECH_INTERACTIVE_QUEUE: str = "speech-interactive"
    CELERY_SPEECH_TRANSCRIBE_QUEUE: str = "speech-transcribe"
    CELERY_SPEECH_MEETINGS_QUEUE: str = "speech-meetings"
    CELERY_MEETING_ANALYSIS_QUEUE: str = "meeting-analysis"
    CELERY_BROKER_KEY_PREFIX: str = Field(default="fullstack-blueprint:", min_length=1)
    CELERY_MEETING_ANALYSIS_RECOVERY_INTERVAL_SECONDS: int = Field(default=60, ge=5, le=300)
    CELERY_SPEECH_RECOVERY_INTERVAL_SECONDS: int = Field(default=60, ge=10)
    CELERY_CONCURRENCY: int = Field(default=2, ge=1)
    CELERY_RESULT_EXPIRES_SECONDS: int = 3600
    # Worker delivery safeguards. Late acknowledgements plus a single-message
    # prefetch make crashes recoverable without allowing one worker to hoard a
    # large batch of work. Individual tasks still own their retry policy.
    CELERY_TASK_TIME_LIMIT_SECONDS: int = Field(default=1800, ge=1)
    CELERY_TASK_SOFT_TIME_LIMIT_SECONDS: int = Field(default=1740, ge=1)
    CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS: int = Field(default=3600, ge=1)
    CELERY_OUTBOX_PUBLISH_INTERVAL_SECONDS: int = Field(default=10, ge=1)
    EAGER_BACKGROUND_MAX_WORKERS: int = 4
    EAGER_BACKGROUND_MAX_PENDING: int = 16

    JWT_SECRET: str
    JWT_ALGORITHM: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int
    REFRESH_TOKEN_EXPIRE_DAYS: int

    FRONTEND_URL: str = "http://localhost:5173"
    COOKIE_SECURE: bool = False
    COOKIE_SAMESITE: str = "lax"
    COOKIE_DOMAIN: str | None = None
    ADMIN_SIGNUP_INVITE_CODE: str = ""
    ACCESS_COOKIE_NAME: str = "blueprint_access"
    REFRESH_COOKIE_NAME: str = "blueprint_refresh"
    CSRF_COOKIE_NAME: str = "blueprint_csrf"
    CSRF_HEADER_NAME: str = "X-CSRF-Token"
    PUBLIC_RATE_LIMIT_REQUESTS: int = 120
    PUBLIC_RATE_LIMIT_WINDOW_SECONDS: int = 60
    AUTH_SIGNIN_LIMIT: int = 10
    AUTH_SIGNIN_WINDOW_SECONDS: int = 60
    AUTH_SIGNUP_LIMIT: int = 5
    AUTH_SIGNUP_WINDOW_SECONDS: int = 3600
    AUTH_FAILURE_LIMIT: int = 8
    AUTH_FAILURE_WINDOW_SECONDS: int = 900
    # Playwright/CI only: raise rate-limit ceilings without disabling them.
    # Ignored when APP_ENV=production even if set.
    E2E_RELAX_RATE_LIMITS: bool = False
    RATE_LIMIT_FAIL_OPEN: bool = True
    HEALTH_READY_PUBLIC: bool = False
    HEALTH_VERSION_PUBLIC: bool = False
    WORKER_HEALTH_REQUIRED: bool = False
    REQUIRE_EMAIL_VERIFICATION: bool = False  # disabled for local dev; re-enable in production
    # Only these reverse proxies may supply X-Forwarded-* headers.  Leave empty
    # when the application receives client traffic directly.
    TRUSTED_PROXY_IPS: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # Email verification / password reset token TTLs (seconds)
    VERIFICATION_TOKEN_TTL: int = 86400  # 24 h
    PASSWORD_RESET_TOKEN_TTL: int = 3600  # 1 h

    # SMTP — leave empty to skip sending (useful in dev)
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "noreply@example.com"
    SMTP_TLS: bool = True

    # Observability
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.2
    OTLP_ENDPOINT: str = ""  # e.g. http://localhost:4317
    OTLP_INSECURE: bool = True
    SETTINGS_API_ENABLED: bool = False
    ADMIN_API_ENABLED: bool = False

    # Messaging bridges (Telegram/WhatsApp). Disabled unless explicitly enabled.
    MESSAGING_ENABLED: bool = False
    ASSISTANT_MAX_TOOLS: int = Field(default=16, ge=1, le=64)
    AI_STREAM_QUEUE_MAX_EVENTS: int = Field(default=256, ge=16, le=10_000)
    MESSAGING_PUBLIC_BASE_URL: str = ""
    MESSAGING_TELEGRAM_TOKEN: str = ""
    MESSAGING_TELEGRAM_WEBHOOK_SECRET: str = ""
    MESSAGING_TELEGRAM_BOT_USERNAME: str = ""
    MESSAGING_RESEND_ENABLED: bool = False
    MESSAGING_CANCEL_ENABLED: bool = False
    MESSAGING_WHATSAPP_ENABLED: bool = False
    # Required operator acknowledgement before production WhatsApp rollout.
    MESSAGING_WHATSAPP_ROLLOUT_ACKNOWLEDGED: bool = False
    # Comma-separated consent categories reviewed for this deployment.
    MESSAGING_WHATSAPP_CONSENT_CATEGORIES: str = ""
    MESSAGING_WHATSAPP_TOKEN: str = ""
    MESSAGING_WHATSAPP_PHONE_ID: str = ""
    MESSAGING_WHATSAPP_APP_SECRET: str = ""
    MESSAGING_WHATSAPP_VERIFY_TOKEN: str = ""
    MESSAGING_WHATSAPP_GRAPH_VERSION: str = ""
    MESSAGING_WHATSAPP_DISPLAY_NUMBER: str = ""
    # Dedicated key for encrypting provider credentials. Never falls back to
    # JWT_SECRET in production.
    MESSAGING_CREDENTIAL_KEY: SecretStr = SecretStr("")
    MESSAGING_MAX_BODY_BYTES: int = Field(default=256 * 1024, ge=1024, le=2 * 1024 * 1024)
    MESSAGING_MAX_EVENTS: int = Field(default=200, ge=1, le=1000)
    MESSAGING_EVENT_MAX_AGE_SECONDS: int = Field(default=86_400, ge=60, le=7 * 86_400)
    MESSAGING_EVENT_FUTURE_SKEW_SECONDS: int = Field(default=30, ge=0, le=600)
    MESSAGING_RECEIPT_CLOCK_SKEW_SECONDS: int = Field(default=300, ge=0, le=3600)
    # Operator-managed generation marker for the environment singleton. Increment
    # after rotating legacy credentials to force old links/pairs/jobs to re-pair.
    MESSAGING_LEGACY_GENERATION: int = Field(default=0, ge=0)
    MESSAGING_PAIR_TTL_SECONDS: int = Field(default=300, ge=60, le=3600)
    MESSAGING_WHATSAPP_SESSION_HOURS: int = Field(default=24, ge=1, le=24)
    MESSAGING_WHATSAPP_SESSION_GRACE_MINUTES: int = Field(default=2, ge=0, le=60)
    MESSAGING_SEND_TIMEOUT_SECONDS: float = Field(default=15.0, gt=0, le=60)
    MESSAGING_LEASE_SECONDS: int = Field(default=120, ge=10, le=3600)
    MESSAGING_MAX_ATTEMPTS: int = Field(default=5, ge=1, le=20)
    MESSAGING_MAX_DELIVERY_ATTEMPTS: int = Field(default=5, ge=1, le=20)
    MESSAGING_RETRY_BASE_SECONDS: int = Field(default=5, ge=1, le=300)
    MESSAGING_RETRY_MAX_SECONDS: int = Field(default=900, ge=1, le=86_400)
    MESSAGING_WORKER_CONCURRENCY: int = Field(default=4, ge=1, le=64)
    MESSAGING_PROVIDER_SEND_RATE_PER_SECOND: int = Field(default=10, ge=1, le=1000)
    MESSAGING_GLOBAL_SEND_RATE_PER_SECOND: int = Field(default=50, ge=1, le=5000)
    MESSAGING_RECIPIENT_SEND_RATE_PER_SECOND: int = Field(default=1, ge=1, le=100)
    MESSAGING_WORKER_POLL_SECONDS: float = Field(default=1.0, gt=0, le=60)
    MESSAGING_PER_LINK_PENDING_LIMIT: int = Field(default=20, ge=1, le=1000)
    MESSAGING_PER_LINK_RATE_LIMIT: int = Field(default=10, ge=1, le=1000)
    MESSAGING_PER_INSTALLATION_RATE_LIMIT: int = Field(default=1000, ge=1, le=100000)
    MESSAGING_MAX_QUEUE_AGE_SECONDS: int = Field(default=86400, ge=60, le=604800)
    MESSAGING_PER_OWNER_DAILY_LIMIT: int = Field(default=200, ge=1, le=100_000)
    MESSAGING_GLOBAL_PENDING_LIMIT: int = Field(default=10_000, ge=1, le=1_000_000)
    MESSAGING_DEDUPE_RETENTION_DAYS: int = Field(default=7, ge=1, le=90)
    MESSAGING_CONTENT_RETENTION_DAYS: int = Field(default=30, ge=1, le=365)
    MESSAGING_METRICS_PORT: int = Field(default=0, ge=0, le=65535)
    MESSAGING_WORKER_HEARTBEAT_SECONDS: int = Field(default=20, ge=5, le=300)
    PROMETHEUS_METRICS_ENABLED: bool = True
    PROMETHEUS_METRICS_PATH: str = "/metrics"
    OTEL_METRICS_EXPORTER: str = "none"
    OTEL_SERVICE_NAME: str = "fullstack-blueprint"
    OTEL_EXPORTER_OTLP_ENDPOINT: str = ""
    OTEL_EXPORTER_OTLP_PROTOCOL: str = "http/protobuf"
    OTEL_TRACES_EXPORTER: str = "none"
    GRAFANA_PUBLIC_URL: str = "http://localhost:3001"
    PROMETHEUS_PUBLIC_URL: str = "http://localhost:9090"
    TEMPO_PUBLIC_URL: str = "http://localhost:3200"
    GRAFANA_APP_OVERVIEW_DASHBOARD_PATH: str = "/d/fastapi-overview/fastapi-overview"
    GRAFANA_API_DASHBOARD_PATH: str = "/d/api-observability/api-observability"
    GRAFANA_FRONTEND_DASHBOARD_PATH: str = "/d/frontend-observability/frontend-observability"
    GRAFANA_DATABASE_DASHBOARD_PATH: str = "/d/database-observability/database-observability"
    GRAFANA_CACHE_DASHBOARD_PATH: str = "/d/cache-observability/cache-observability"
    GRAFANA_WORKERS_DASHBOARD_PATH: str = "/d/workers-observability/workers-observability"
    GRAFANA_SCHEDULED_TASKS_DASHBOARD_PATH: str = (
        "/d/scheduled-tasks-observability/scheduled-tasks-observability"
    )
    GRAFANA_ERRORS_DASHBOARD_PATH: str = "/d/errors-observability/errors-observability"
    GRAFANA_TEMPO_EXPLORE_PATH: str = "/explore"

    # Object storage (S3-compatible, e.g. AWS S3 or MinIO)
    STORAGE_BUCKET: str = ""
    STORAGE_REGION: str = "us-east-1"
    STORAGE_ENDPOINT_URL: str = ""
    STORAGE_ACCESS_KEY: str = ""
    STORAGE_SECRET_KEY: str = ""
    STORAGE_USE_SSL: bool = False
    STORAGE_FORCE_PATH_STYLE: bool = True
    STORAGE_PUBLIC_BASE_URL: str = ""
    STORAGE_AUTO_CREATE_BUCKET: bool = False
    STORAGE_PUBLIC_READ: bool = False
    STORAGE_REQUIRED: bool = False
    STORAGE_AVATAR_MAX_BYTES: int = 5 * 1024 * 1024
    STORAGE_MAX_OBJECT_BYTES: int = 100 * 1024 * 1024
    STORAGE_PROVIDER: str = "s3"
    STORAGE_LOCAL_ROOT: str = "var/storage"
    STORAGE_QUOTA_BYTES_PER_USER: int = 1 * 1024 * 1024 * 1024
    STORAGE_SIGNED_URL_TTL_SECONDS: int = 300

    WEBHOOK_ALLOWED_HOSTS: str = ""  # comma-separated exact hostnames
    INTEGRATIONS_ENABLED: bool = True
    INTEGRATION_ALLOWED_HOSTS: str = ""
    ANALYTICS_ENABLED: bool = False
    ANALYTICS_POSTHOG_ENABLED: bool = False
    ANALYTICS_POSTHOG_HOST: str = ""
    ANALYTICS_POSTHOG_API_KEY: str = ""

    AI_DEFAULT_PROVIDER: str = "local"
    AI_EMBEDDING_PROVIDER: str = "local"
    AI_LOCAL_MODEL_NAME: str = "local-heuristic"
    AI_MAX_OUTPUT_TOKENS: int = 1024
    AI_EVALUATION_CONCURRENCY: int = 3
    AI_RATE_LIMIT_REQUESTS: int = 30
    AI_RATE_LIMIT_WINDOW_SECONDS: int = 60
    AI_REQUEST_TIMEOUT_SECONDS: float = 60.0
    AI_INTERACTIVE_ORCHESTRATION_TIMEOUT_SECONDS: float = Field(default=120.0, gt=0, le=600)
    AI_RETRY_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=6)
    AI_MAX_CONCURRENT_REQUESTS: int = Field(default=16, ge=1, le=256)
    AI_PROVIDER_QUEUE_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0, le=60)
    AI_CIRCUIT_BREAKER_FAILURE_THRESHOLD: int = Field(default=5, ge=1, le=100)
    AI_CIRCUIT_BREAKER_COOLDOWN_SECONDS: float = Field(default=30.0, ge=0)
    AI_STREAM_HEARTBEAT_SECONDS: float = Field(default=15.0, gt=0)
    AI_MAX_TOOL_CALLS: int = Field(default=8, ge=0, le=64)
    AI_OPENAI_API_MODE: Literal["responses", "chat_completions"] = "responses"
    AI_MODEL_REGISTRY_JSON: str = ""
    AI_DEFAULT_REGION: str = ""
    AI_ALLOWED_REGIONS: Annotated[list[str], NoDecode] = Field(default_factory=list)
    AI_TENANT_MAX_COST_MICROS: int | None = Field(default=None, ge=0)
    AI_ORCHESTRATOR: str = "pydantic_ai"
    AI_AGENT_MAX_STEPS: int = Field(default=8, ge=1, le=64)
    AI_AGENT_MAX_TOOL_CALLS: int = Field(default=8, ge=0, le=64)
    AI_AGENT_MAX_TOKENS: int = Field(default=16_000, ge=1)
    AI_AGENT_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0, le=3600)
    AI_APPROVAL_TTL_SECONDS: int = Field(default=900, ge=30, le=86_400)
    AI_APPROVAL_EXECUTION_LEASE_SECONDS: int = Field(default=300, ge=30, le=3_600)
    AI_TURN_LEASE_SECONDS: int = Field(default=300, ge=30, le=3_600)
    ASSISTANT_MCP_TOOL_RESERVE: int = Field(default=4, ge=0, le=32)
    INTEGRATION_CREDENTIAL_KEY: SecretStr = SecretStr("")
    INTEGRATION_CREDENTIAL_PREVIOUS_KEYS_JSON: SecretStr = SecretStr("[]")
    AI_MCP_ENABLED: bool = False
    # MCP-B02 gates: multiple accounts per owner scope/server and
    # organization-owned integrations stay disabled until acceptance passes.
    AI_MCP_MULTIPLE_ACCOUNTS: bool = False
    AI_MCP_ORGANIZATION_INTEGRATIONS: bool = False
    AI_AGENTS_ENABLED: bool = True
    AI_MCP_CREDENTIAL_KEY: SecretStr = SecretStr("")
    AI_MCP_SERVERS_JSON: str = ""
    AI_MCP_ALLOWED_HOSTS: Annotated[list[str], NoDecode] = Field(default_factory=list)
    AI_MCP_CONNECT_TIMEOUT_SECONDS: float = Field(default=3.0, gt=0, le=30)
    AI_MCP_DISCOVERY_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=120)
    AI_MCP_CALL_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=300)
    AI_MCP_MAX_RESPONSE_BYTES: int = Field(default=1_048_576, ge=1024, le=16 * 1024 * 1024)
    AI_MCP_MAX_ARGUMENT_BYTES: int = Field(default=65_536, ge=1024, le=1 * 1024 * 1024)
    AI_MCP_MAX_SCHEMA_BYTES: int = Field(default=65_536, ge=1024, le=1 * 1024 * 1024)
    AI_MCP_MAX_CONCURRENT_CALLS: int = Field(default=5, ge=1, le=256)
    AI_WORKFLOW_BACKEND: str = "database"
    AI_COMPATIBLE_BASE_URL: str = ""
    AI_COMPATIBLE_API_KEY: str = ""
    AI_COMPATIBLE_DEFAULT_MODEL: str = "local-compatible"
    AI_COMPATIBLE_EMBEDDING_MODEL: str = ""
    AI_COMPATIBLE_API_MODE: Literal["responses", "chat_completions"] = "chat_completions"
    AI_COMPATIBLE_OLLAMA_NATIVE_JSON: bool = False
    AI_COMPATIBLE_REASONING_MODE: Literal["auto", "off", "low", "medium", "high"] = "auto"
    AI_TRUSTED_INFERENCE_ENDPOINTS: str = ""
    AI_ALLOW_UNREGISTERED_MODELS: bool = False
    AI_DISCOVERY_CACHE_SECONDS: float = 30.0
    OPENAI_API_KEY: str = ""
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    OPENAI_DEFAULT_MODEL: str = "gpt-4.1-mini"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_BASE_URL: str = "https://api.anthropic.com/v1"
    ANTHROPIC_DEFAULT_MODEL: str = "claude-3-5-sonnet-latest"

    STT_ENABLED: bool = False
    STT_MODEL: str = "gpt-transcribe"
    STT_MAX_AUDIO_BYTES: int = Field(default=5 * 1024 * 1024, ge=1, le=5 * 1024 * 1024)
    STT_MAX_NORMALIZED_BYTES: int = Field(default=4 * 1024 * 1024, ge=1, le=16 * 1024 * 1024)
    STT_MAX_DURATION_SECONDS: float = Field(default=60.0, gt=0, le=600)
    STT_MEDIA_INSPECTION_SECONDS: float = Field(default=10.0, gt=0, le=60)
    STT_MEDIA_QUEUE_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=120)
    STT_MAX_MEDIA_CONCURRENCY: int = Field(default=2, ge=1, le=64)
    STT_MAX_CHANNELS: int = Field(default=2, ge=1, le=8)
    STT_MIN_SAMPLE_RATE: int = Field(default=8_000, ge=1_000, le=192_000)
    STT_MAX_SAMPLE_RATE: int = Field(default=48_000, ge=8_000, le=384_000)
    STT_RATE_LIMIT_REQUESTS: int = Field(default=10, ge=0)
    STT_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1)
    STT_MAX_CONCURRENT_REQUESTS: int = Field(default=4, ge=1, le=256)
    STT_PROVIDER_QUEUE_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=120)
    STT_CONCURRENCY_SLOT_TTL_SECONDS: int = Field(default=300, ge=30, le=3_600)
    STT_DAILY_AUDIO_SECONDS_PER_USER: int = Field(default=1_800, ge=0)
    STT_DAILY_AUDIO_SECONDS_PER_ORGANIZATION: int = Field(default=0, ge=0)
    STT_PROVIDER: Literal["faster_whisper", "openai", "deepseek"] = "faster_whisper"
    STT_LOCAL_MODEL: str = "small"
    STT_LOCAL_DEVICE: str = "cpu"
    STT_LOCAL_COMPUTE_TYPE: str = "int8"
    STT_BASE_URL: str = "http://127.0.0.1:8001/v1"
    STT_API_KEY: SecretStr = SecretStr("")
    DEEPSEEK_API_KEY: str = ""
    STT_ENGINE: Literal["faster_whisper", "http"] = "faster_whisper"

    STT_HTTP_PROVIDER: str = "openai"
    STT_HTTP_MODEL: str = "gpt-transcribe"

    STT_EXECUTION_TIMEOUT_SECONDS: float = 120.0
    STT_PERSIST_RECORDINGS: bool = False
    STT_LOCAL_WORKERS: int = Field(default=1, ge=1, le=64)
    STT_CPU_THREADS: int = Field(default=4, ge=1, le=128)

    STT_LANGUAGE: str = "auto"
    STT_BEAM_SIZE: int = 3
    STT_VAD_ENABLED: bool = True
    STT_WORD_TIMESTAMPS: bool = False

    # Optional API warmup; local transcription loads the model on demand.
    STT_PRELOAD_MODEL: bool = False
    STT_PRELOAD_TIMEOUT_SECONDS: float = Field(default=120.0, gt=0, le=600)
    # Prefer a provisioned/cached model; do not contact Hugging Face at startup
    # when a local snapshot already satisfies the pinned model.
    STT_LOCAL_FILES_ONLY: bool = False
    STT_HTTP_VERBOSE_JSON: bool = True
    STT_HTTP_SUPPORTS_LIVE: bool = False
    STT_DICTATION_DAILY_AUDIO_SECONDS_PER_USER: int = Field(default=0, ge=0)
    STT_MEETING_DAILY_AUDIO_SECONDS_PER_USER: int = Field(default=7_200, ge=0)
    STT_MEETING_DAILY_AUDIO_SECONDS_PER_ORGANIZATION: int = Field(default=0, ge=0)
    STT_MEETING_MAX_DURATION_SECONDS: float = Field(default=14_400.0, gt=0, le=86_400)
    STT_MEETING_MAX_AUDIO_BYTES: int = Field(default=512 * 1024 * 1024, ge=1)
    STT_STREAM_CHUNK_SECONDS: float = Field(default=5.0, gt=0, le=60)
    STT_MAX_SEGMENT_BYTES: int = Field(default=8 * 1024 * 1024, ge=1)
    STT_WINDOW_SECONDS: float = Field(default=30.0, gt=0, le=120)
    STT_WINDOW_OVERLAP_SECONDS: float = Field(default=1.0, ge=0, le=5)
    STT_LIVE_ENABLED: bool = False
    STT_LIVE_MAX_CONNECTIONS_PER_USER: int = Field(default=1, ge=1, le=8)
    STT_LIVE_MAX_FRAME_BYTES: int = Field(default=1 * 1024 * 1024, ge=1024)
    STT_LIVE_MAX_BUFFER_BYTES: int = Field(default=2 * 1024 * 1024, ge=1024)
    STT_LIVE_IDLE_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0, le=600)
    STT_LIVE_MAX_SESSION_SECONDS: float = Field(default=3600.0, gt=0, le=21_600)
    STT_LIVE_WINDOW_SECONDS: float = Field(default=10.0, gt=0, le=60)
    STT_LIVE_OVERLAP_SECONDS: float = Field(default=2.0, ge=0, le=10)
    STT_LIVE_SESSION_TTL_SECONDS: int = Field(default=3600, ge=60, le=21_600)
    STT_TEMPORARY_RETENTION_HOURS: int = Field(default=24, ge=1)
    STT_PRIVATE_RETENTION_HOURS: int = Field(default=24, ge=1)
    STT_STANDARD_RETENTION_DAYS: int = Field(default=90, ge=1)
    STT_TRANSCRIPT_RETENTION_DAYS: int = Field(default=90, ge=1)
    # Central confidentiality policy. local_only never allows remote audio,
    # text, embeddings or tools; hybrid allows remote text after local STT;
    # cloud_allowed permits configured remote providers.
    PROCESSING_POLICY: Literal["local_only", "hybrid", "cloud_allowed"] = "cloud_allowed"
    PROCESSING_HYBRID_EXTERNAL_TOOLS: bool = False
    MEETING_ANALYSIS_CONCURRENCY: int = Field(default=2, ge=1, le=8)
    MEETING_ANALYSIS_ENABLED: bool = True
    MEETING_INDEX_TRANSCRIPTS: bool = True
    MEETING_ANALYSIS_AUTO_START: bool = True
    MEETING_ANALYSIS_LEASE_SECONDS: int = Field(default=60, ge=30, le=7200)
    MEETING_ANALYSIS_RECOVERY_LIMIT: int = Field(default=100, ge=1, le=1000)
    MEETING_ANALYSIS_MAX_ACTIVE_RUNS: int = Field(default=8, ge=1, le=256)
    MEETING_ANALYSIS_MAX_ACTIVE_RUNS_PER_TENANT: int = Field(default=2, ge=1, le=64)
    MEETING_ANALYSIS_CHUNK_TOKENS: int = Field(default=6000, ge=500, le=32_000)
    MEETING_ANALYSIS_OVERLAP_SEGMENTS: int = Field(default=4, ge=0, le=20)
    MEETING_ANALYSIS_MAX_ATTEMPTS: int = Field(default=2, ge=1, le=5)
    MEETING_ANALYSIS_MAX_OUTPUT_TOKENS: int = Field(default=4000, ge=256, le=16_000)
    MEETING_ANALYSIS_SHORT_MAX_OUTPUT_TOKENS: int = Field(default=768, ge=256, le=4096)
    MEETING_ANALYSIS_SHORT_TRANSCRIPT_MAX_CHARS: int = Field(default=500, ge=50, le=2000)
    MEETING_ANALYSIS_MAX_TOTAL_TOKENS: int = Field(default=200_000, ge=1_000, le=2_000_000)
    MEETING_ANALYSIS_REQUEST_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0, le=300)
    MEETING_ANALYSIS_SHORT_RUN_TIMEOUT_SECONDS: float = Field(default=120.0, gt=0, le=900)

    # Dedicated speech-adjacent domain modules.
    MEETINGS_DIARIZATION_PROVIDER: str = "none"

    # Mem0 / agent memory
    MEM0_MODE: str = "hosted"
    MEMORY_PROVIDER: str = ""
    MEM0_API_KEY: str = ""
    MEM0_ORG_ID: str = ""
    MEM0_PROJECT_ID: str = ""
    MEM0_BASE_URL: str = ""
    MEM0_ALLOWED_HOSTS: str = ""
    MEMORY_PROVIDER_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0, le=300)
    MEMORY_PROVIDER_INIT_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0, le=300)
    MEM0_OSS_LLM_PROVIDER: str = "ollama"
    MEM0_OSS_LLM_MODEL: str = ""
    MEM0_OSS_LLM_API_KEY: str = Field(default="", repr=False)
    MEM0_OSS_LLM_BASE_URL: str = ""
    MEM0_OSS_EMBEDDER_PROVIDER: str = "ollama"
    MEM0_OSS_EMBEDDER_MODEL: str = ""
    MEM0_OSS_EMBEDDER_API_KEY: str = Field(default="", repr=False)
    MEM0_OSS_EMBEDDER_BASE_URL: str = ""
    MEM0_OSS_VECTOR_STORE_PROVIDER: str = "qdrant"
    MEM0_OSS_VECTOR_STORE_CONFIG_JSON: str = ""
    MEM0_OSS_COLLECTION_NAME: str = "blueprint_memory"
    MEM0_OSS_EMBEDDING_DIMENSIONS: int = 0
    MEMORY_ENABLED: bool = False
    MEMORY_WRITE_ENABLED: bool = True
    MEMORY_AUDIT_ENABLED: bool = True
    MEMORY_DEFAULT_LIMIT: int = 10
    MEMORY_MIN_CONFIDENCE: float = 0.65
    MEMORY_SESSION_TTL_DAYS: int = 30
    MEMORY_DEFAULT_RETENTION_DAYS: int = 365
    MEMORY_CONSENT_REQUIRED: bool = False
    MEMORY_SENSITIVE_FILTER_ENABLED: bool = True
    # Memory intelligence pipeline. Semantic extraction requires a generation
    # model through the canonical AI gateway; the deterministic fallback is
    # explicit and lower-confidence.
    MEMORY_EXTRACTION_ENABLED: bool = True
    MEMORY_EXTRACTION_MODEL: str = ""
    MEMORY_EXTRACTION_TIMEOUT_SECONDS: float = Field(default=20.0, gt=0, le=120)
    MEMORY_EXTRACTION_MAX_ATTEMPTS: int = Field(default=2, ge=1, le=5)
    MEMORY_EXTRACTION_FALLBACK_ENABLED: bool = False
    MEMORY_HYBRID_SEARCH_ENABLED: bool = True
    MEMORY_ENTITY_EXTRACTION_ENABLED: bool = True
    MEMORY_CONSOLIDATION_ENABLED: bool = True
    MEMORY_CONSOLIDATION_CANDIDATE_LIMIT: int = Field(default=20, ge=1, le=200)
    MEMORY_TOP_K: int = Field(default=10, ge=1, le=100)
    MEMORY_CONTEXT_TOKEN_BUDGET: int = Field(default=1200, ge=100, le=20_000)
    MEMORY_DEDUP_THRESHOLD: float = Field(default=0.92, ge=0, le=1)
    MEMORY_MAX_CONCURRENCY: int = Field(default=4, ge=1, le=32)

    # RAG
    RAG_ENABLED: bool = False
    RAG_VECTOR_BACKEND: str = "pgvector"
    RAG_EMBEDDING_PROVIDER: str = ""
    RAG_EMBEDDING_MODEL: str = "text-embedding-3-small"
    RAG_EMBEDDING_MODEL_VERSION: str = ""
    RAG_EMBEDDING_DIMENSIONS: int = 1536
    RAG_EMBEDDING_PREPROCESSING_VERSION: str = "unicode-nfc-v1"
    RAG_EMBEDDING_QUERY_INSTRUCTION: str = ""
    RAG_EMBEDDING_REGISTRY_JSON: str = ""
    RAG_EMBEDDING_INDEX_LIFECYCLE: str = "database"
    RAG_CHUNK_SIZE: int = 1000
    RAG_CHUNK_OVERLAP: int = 150
    RAG_CHUNK_POLICY_VERSION: str = "structure-v2"
    RAG_PARENT_WINDOW_SIZE: int = 3
    RAG_TOP_K: int = 5
    RAG_SCORE_THRESHOLD: float = 0.3
    RAG_RERANK_ENABLED: bool = False
    RAG_RERANK_HEURISTIC_ENABLED: bool = False
    RAG_RERANK_MAX_DEPTH: int = 40
    RAG_RERANK_MODE: Literal["none", "heuristic", "cross_encoder", "provider"] | None = None
    RAG_RERANK_MODEL: str = ""
    RAG_RERANK_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0, le=10)
    RAG_COHERE_API_KEY: SecretStr = Field(default_factory=lambda: SecretStr(""))
    RAG_CONTEXT_OVERLAP_DEDUPE_THRESHOLD: float = 0.8
    RAG_EXPECTED_VECTOR_DIMENSIONS: int = 1536
    RAG_EXACT_VECTOR_FALLBACK_MAX_ROWS: int = 5000
    RAG_REQUIRE_ANN_INDEX: bool = False
    RAG_PGVECTOR_ITERATIVE_SCAN: bool = False
    RAG_MAX_CONTEXT_TOKENS: int = 6000
    RAG_ALLOWED_FILE_TYPES: str = "pdf,txt,md,docx,csv"
    RAG_MAX_FILE_BYTES: int = 10 * 1024 * 1024
    RAG_MAX_DOCUMENT_PAGES: int = Field(default=2000, ge=1, le=10_000)
    RAG_MAX_DOCUMENT_CHARACTERS: int = Field(default=5_000_000, ge=1, le=50_000_000)
    RAG_MAX_INGESTION_CHUNKS: int = Field(default=2000, ge=1, le=5000)
    RAG_MAX_INGESTION_TOKENS: int = Field(default=1_000_000, ge=1, le=5_000_000)
    RAG_MALWARE_SCAN_ENABLED: bool = False
    RAG_MALWARE_SCAN_REQUIRED: bool = False
    RAG_MALWARE_SCANNER: str = "none"
    RAG_DOCLING_ENABLED: bool = False
    RAG_UPLOAD_CHUNK_SIZE: int = 256 * 1024
    RAG_EMBEDDING_BATCH_SIZE: int = 32
    RAG_EMBEDDING_BATCH_CONCURRENCY: int = 2
    RAG_ASK_PROMPT_TEMPLATE_KEY: str = "rag-answer"
    RAG_ASK_TIMEOUT_SECONDS: float = 45.0
    RAG_RETRIEVAL_TIMEOUT_SECONDS: float = 30.0
    # Hybrid retrieval
    RAG_DENSE_CANDIDATES: int = 40
    RAG_LEXICAL_CANDIDATES: int = 40
    RAG_RETRIEVAL_BRANCH_CONCURRENCY: int = 2
    RAG_QUERY_VARIANT_CONCURRENCY: int = 3
    RAG_FUSION_METHOD: str = "rrf"
    RAG_RRF_K: int = 60
    RAG_SOURCE_MAX_CHUNKS_PER_DOCUMENT: int = 3
    RAG_EVIDENCE_TOP_K: int = 12
    # Maximum document-finding fan-in for each reduction node; never a document
    # exclusion limit.
    RAG_SYNTHESIS_MAX_DOCUMENTS: int = 25
    RAG_SYNTHESIS_REDUCE_TOKEN_BUDGET: int = 6000
    RAG_SYNTHESIS_BATCH_SIZE: int = 8
    RAG_SYNTHESIS_ASYNC_DOCUMENT_THRESHOLD: int = 8
    RAG_SYNTHESIS_PASSAGES_PER_DOCUMENT: int = 3
    RAG_PARENT_CONTEXT_ENABLED: bool = False
    RAG_RETRIEVAL_ALGORITHM_VERSION: str = "hybrid-rrf-v2"
    RAG_CHUNKER_VERSION: str = "structure-v2"
    RAG_PDF_PARSER: str = "auto"
    RAG_PDF_OCR_ENABLED: bool = False
    RAG_PDF_OCR_MIN_TEXT_CHARS: int = 40
    RAG_PDF_TEXT_QUALITY_THRESHOLD: float = 0.65
    RAG_PDF_TABLE_EXTRACTION_ENABLED: bool = False
    RAG_PDF_HEADER_FOOTER_SUPPRESSION: bool = True
    RAG_TEXT_DECODE_MAX_REPLACEMENT_RATIO: float = 0.02
    RAG_CONTEXT_ORDERING_POLICY: str = "relevance"
    RAG_PARSER_VERSION: str = "pdf-auto-v1"
    RAG_INDEX_VERSION: str = "pgvector-fts-v1"

    CORS_ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = Field(default_factory=list)
    ALLOWED_HOSTS: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @property
    def stt_engine(self) -> str:
        """Resolved speech execution engine.

        ``STT_ENGINE`` is authoritative whenever it was explicitly configured.
        Legacy configurations that only set ``STT_PROVIDER`` to a cloud vendor
        still resolve to HTTP for migration compatibility.
        """
        if "STT_ENGINE" in self.model_fields_set:
            return self.STT_ENGINE
        if self.STT_PROVIDER in {"openai", "deepseek"}:
            return "http"
        return self.STT_ENGINE

    @property
    def stt_http_provider(self) -> str:
        return (self.STT_HTTP_PROVIDER or self.STT_PROVIDER).strip()

    @property
    def stt_http_model(self) -> str:
        return (self.STT_HTTP_MODEL or self.STT_MODEL).strip()

    def stt_daily_audio_limit(self, mode: str) -> int:
        """Return the per-user daily audio budget for a recording mode."""
        if mode == "meeting":
            return self.STT_MEETING_DAILY_AUDIO_SECONDS_PER_USER
        if self.STT_DICTATION_DAILY_AUDIO_SECONDS_PER_USER > 0:
            return self.STT_DICTATION_DAILY_AUDIO_SECONDS_PER_USER
        return self.STT_DAILY_AUDIO_SECONDS_PER_USER

    def stt_org_audio_limit(self, mode: str) -> int:
        if mode == "meeting":
            return self.STT_MEETING_DAILY_AUDIO_SECONDS_PER_ORGANIZATION
        return self.STT_DAILY_AUDIO_SECONDS_PER_ORGANIZATION

    @property
    def celery_broker_url(self) -> str:
        return self.CELERY_BROKER_URL or self.REDIS_URL

    @property
    def celery_result_backend(self) -> str:
        return self.CELERY_RESULT_BACKEND or self.REDIS_URL

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.lower() == "production"

    @property
    def e2e_rate_limits_relaxed(self) -> bool:
        """True only for explicit non-production E2E/CI rate-limit relaxation."""
        return bool(self.E2E_RELAX_RATE_LIMITS) and not self.is_production

    def effective_rate_limit(self, configured: int, *, relaxed_floor: int) -> int:
        """Return configured limit, optionally raising a floor for E2E (never disables)."""
        if configured <= 0:
            return configured
        if self.e2e_rate_limits_relaxed:
            return max(configured, relaxed_floor)
        return configured

    @property
    def effective_public_rate_limit_requests(self) -> int:
        return self.effective_rate_limit(self.PUBLIC_RATE_LIMIT_REQUESTS, relaxed_floor=5_000)

    @property
    def effective_auth_signin_limit(self) -> int:
        return self.effective_rate_limit(self.AUTH_SIGNIN_LIMIT, relaxed_floor=100)

    @property
    def effective_auth_signup_limit(self) -> int:
        return self.effective_rate_limit(self.AUTH_SIGNUP_LIMIT, relaxed_floor=50)

    @property
    def allowed_origins(self) -> list[str]:
        return self.CORS_ALLOWED_ORIGINS or [self.FRONTEND_URL]

    @property
    def content_security_policy(self) -> str:
        connect_src = " ".join(dict.fromkeys(["'self'", *self.allowed_origins]))
        return (
            "default-src 'self'; "
            f"connect-src {connect_src}; "
            "img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; "
            "base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
        )

    @field_validator("MESSAGING_PUBLIC_BASE_URL")
    @classmethod
    def messaging_public_url(cls, value: str) -> str:
        if not value:
            return ""
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in {"", "/"}
        ):
            raise ValueError("Messaging public base URL must be an HTTPS origin")
        return value.rstrip("/")

    @field_validator("COOKIE_SAMESITE")
    @classmethod
    def validate_cookie_samesite(cls, value: str) -> str:
        normalized = value.lower()
        if normalized not in {"lax", "strict", "none"}:
            raise ValueError("COOKIE_SAMESITE must be one of: lax, strict, none")
        return normalized

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if normalized not in allowed:
            return "INFO"
        return normalized

    @field_validator("LOG_FORMAT")
    @classmethod
    def validate_log_format(cls, value: str) -> str:
        normalized = value.lower()
        if normalized not in {"text", "json"}:
            raise ValueError("LOG_FORMAT must be text or json")
        return normalized

    @field_validator("MAX_REQUEST_BODY_BYTES")
    @classmethod
    def validate_request_body_limit(cls, value: int) -> int:
        if value < 1 or value > 1024 * 1024 * 1024:
            raise ValueError("MAX_REQUEST_BODY_BYTES must be between 1 byte and 1 GiB")
        return value

    @field_validator("LOG_RETENTION_DAYS")
    @classmethod
    def validate_log_retention_days(cls, value: int) -> int:
        if value < 1 or value > MAX_LOG_RETENTION_DAYS:
            return 1
        return value

    @field_validator("SLOW_REQUEST_MS")
    @classmethod
    def validate_slow_request_ms(cls, value: int) -> int:
        return value if value >= 1 else 1000

    @field_validator("SLOW_JOB_MS")
    @classmethod
    def validate_slow_job_ms(cls, value: int) -> int:
        return value if value >= 1 else 5000

    @field_validator("SLOW_EXTERNAL_CALL_MS")
    @classmethod
    def validate_slow_external_call_ms(cls, value: int) -> int:
        return value if value >= 1 else 3000

    @field_validator("JWT_SECRET")
    @classmethod
    def validate_jwt_secret(cls, value: str) -> str:
        stripped = value.strip()
        if _is_weak_jwt_secret(stripped):
            raise ValueError("JWT_SECRET must be a high-entropy secret with at least 32 characters")
        return stripped

    @field_validator("MESSAGING_WHATSAPP_GRAPH_VERSION")
    @classmethod
    def validate_messaging_graph_version(cls, value: str) -> str:
        normalized = value.strip()
        if normalized and not re.fullmatch(r"v\d{1,3}\.\d{1,3}", normalized):
            raise ValueError("MESSAGING_WHATSAPP_GRAPH_VERSION must look like v<major>.<minor>")
        return normalized

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def validate_jwt_algorithm(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"HS256", "HS384", "HS512"}:
            raise ValueError("JWT_ALGORITHM must be a supported HMAC SHA-2 algorithm")
        return normalized

    @field_validator("ACCESS_TOKEN_EXPIRE_MINUTES")
    @classmethod
    def validate_access_ttl(cls, value: int) -> int:
        if value <= 0 or value > MAX_ACCESS_TOKEN_EXPIRE_MINUTES:
            raise ValueError("ACCESS_TOKEN_EXPIRE_MINUTES must be between 1 and 30")
        return value

    @field_validator("REFRESH_TOKEN_EXPIRE_DAYS")
    @classmethod
    def validate_refresh_ttl(cls, value: int) -> int:
        if value <= 0 or value > MAX_REFRESH_TOKEN_EXPIRE_DAYS:
            raise ValueError("REFRESH_TOKEN_EXPIRE_DAYS must be between 1 and 30")
        return value

    @field_validator("CORS_ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_cors_allowed_origins(cls, value):
        if value in (None, ""):
            return []
        if isinstance(value, str):
            normalized = value.strip()
            if normalized.startswith(("'", '"')) and normalized.endswith(("'", '"')):
                normalized = normalized[1:-1].strip()
            if normalized.startswith("["):
                parsed = json.loads(normalized)
                if not isinstance(parsed, list):
                    raise ValueError(
                        "CORS_ALLOWED_ORIGINS must be a list or comma-separated string"
                    )
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [item.strip() for item in normalized.split(",") if item.strip()]
        return value

    @field_validator("TRUSTED_PROXY_IPS", mode="before")
    @classmethod
    def parse_trusted_proxy_ips(cls, value):
        if value in (None, ""):
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("ALLOWED_HOSTS", mode="before")
    @classmethod
    def parse_allowed_hosts(cls, value):
        if value in (None, ""):
            return []
        if isinstance(value, str):
            return [item.strip().lower() for item in value.split(",") if item.strip()]
        return value

    @field_validator("AI_ALLOWED_REGIONS", mode="before")
    @classmethod
    def parse_ai_allowed_regions(cls, value):
        if value in (None, ""):
            return []
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("AI_MCP_ALLOWED_HOSTS", mode="before")
    @classmethod
    def parse_ai_mcp_allowed_hosts(cls, value):
        if value is None or value == "":
            return []
        if isinstance(value, str):
            raw = value.strip()
            if raw.startswith("["):
                try:
                    value = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise ValueError(
                        "MCP allowed hosts must be valid JSON or comma-separated"
                    ) from exc
            else:
                value = raw.split(",")
        if not isinstance(value, (list, tuple)):
            raise ValueError("MCP allowed hosts must be a list")
        if any(not isinstance(item, str) for item in value):
            raise ValueError("MCP hostnames must be strings")
        hosts: set[str] = set()
        for item in value:
            host = item.strip().lower()
            if not host:
                continue
            if "*" in host or "://" in host or "/" in host:
                raise ValueError("MCP allowed hosts must be hostnames without wildcards or schemes")
            hosts.add(host)
        return sorted(hosts)

    @model_validator(mode="after")
    def validate_security_posture(self):
        if not (
            self.CELERY_TASK_SOFT_TIME_LIMIT_SECONDS
            < self.CELERY_TASK_TIME_LIMIT_SECONDS
            < self.CELERY_BROKER_VISIBILITY_TIMEOUT_SECONDS
        ):
            raise ValueError(
                "Celery requires soft timeout < hard timeout < broker visibility timeout"
            )
        # Keep developer-only Mem0 credentials out of test defaults while still
        # loading harmless local AI defaults used by provider routing tests.
        if self.APP_ENV.lower() == "test":
            self.MEMORY_PROVIDER = ""
            self.MEM0_MODE = "hosted"
            self.MEM0_API_KEY = ""
        if bool(self.STORAGE_ACCESS_KEY) != bool(self.STORAGE_SECRET_KEY):
            raise ValueError("Both storage credentials must be provided together")
        if self.STORAGE_REQUIRED and not self.STORAGE_BUCKET:
            raise ValueError("Storage is required but STORAGE_BUCKET is empty")
        if self.STT_ENABLED and self.STORAGE_PUBLIC_READ:
            raise ValueError("Meeting recordings require private object storage")
        if self.COOKIE_SAMESITE == "none" and not self.COOKIE_SECURE:
            raise ValueError("COOKIE_SECURE must be true when COOKIE_SAMESITE is 'none'")
        self._validate_production_security()
        return self

    def _validate_production_security(self) -> None:
        if not self.is_production:
            return
        if self.JWT_SECRET == "local-dev-only-change-me-not-for-production-use":  # noqa: S105
            raise ValueError("Set a unique JWT_SECRET in production")
        if self.MESSAGING_ENABLED and (
            len(self.MESSAGING_CREDENTIAL_KEY.get_secret_value())
            < MIN_MESSAGING_CREDENTIAL_KEY_LENGTH
        ):
            raise ValueError(
                "MESSAGING_CREDENTIAL_KEY must be at least 32 characters when messaging is enabled"
            )
        self._validate_messaging_rollout()
        if self.REQUIRE_EMAIL_VERIFICATION and not self.SMTP_HOST:
            raise ValueError("Configure SMTP before requiring email verification")
        if not self.COOKIE_SECURE:
            raise ValueError("COOKIE_SECURE must be enabled in production")
        if not self.CORS_ALLOWED_ORIGINS:
            raise ValueError("CORS_ALLOWED_ORIGINS must be explicit in production")
        if "*" in self.CORS_ALLOWED_ORIGINS:
            raise ValueError("Wildcard CORS origins are not allowed with cookie credentials")
        if not self.ALLOWED_HOSTS:
            raise ValueError("ALLOWED_HOSTS must be explicit in production")
        if not self._has_positive_public_rate_limit():
            raise ValueError("Public rate limits must be positive in production")
        self._validate_production_logging()
        self._validate_production_origins()

    def _validate_messaging_rollout(self) -> None:
        if not self.MESSAGING_WHATSAPP_ENABLED:
            return
        if not self.MESSAGING_WHATSAPP_ROLLOUT_ACKNOWLEDGED:
            raise ValueError(
                "Set MESSAGING_WHATSAPP_ROLLOUT_ACKNOWLEDGED=true after operator review"
            )
        if not self.MESSAGING_WHATSAPP_CONSENT_CATEGORIES.strip():
            raise ValueError(
                "Record reviewed MESSAGING_WHATSAPP_CONSENT_CATEGORIES before enabling WhatsApp"
            )

    def _validate_production_logging(self) -> None:
        if self.RATE_LIMIT_FAIL_OPEN:
            raise ValueError("RATE_LIMIT_FAIL_OPEN must be false in production")
        if self.LOG_FORMAT != "json":
            raise ValueError("LOG_FORMAT must be json in production")

    def _has_positive_public_rate_limit(self) -> bool:
        return self.PUBLIC_RATE_LIMIT_REQUESTS > 0 and self.PUBLIC_RATE_LIMIT_WINDOW_SECONDS > 0

    def _validate_production_origins(self) -> None:
        origins = [self.FRONTEND_URL, *self.allowed_origins]
        if any(not origin.startswith("https://") for origin in origins):
            raise ValueError("CORS_ALLOWED_ORIGINS/FRONTEND_URL must use https in production")


settings = Settings.model_validate({})
