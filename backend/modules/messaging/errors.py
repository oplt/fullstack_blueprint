"""Bounded transport failure vocabulary, shared with public diagnostics contracts."""

from typing import Literal, get_args

TransportErrorCode = Literal[
    "delivery_unconfirmed",
    "delivery_timeout",
    "invalid_provider_config",
    "invalid_provider_response",
    "invalid_recipient",
    "provider_auth_failed",
    "provider_disabled",
    "provider_rate_limited",
    "provider_rejected",
    "provider_timeout",
    "provider_unavailable",
]
DiagnosticErrorCode = Literal[
    TransportErrorCode,
    "channel_unavailable",
    "processing_policy_blocked",
    "local_ai_unavailable",
    "local_prompt_missing",
    "ai_timeout",
    "ai_execution_failed",
    "empty_message",
    "empty_ai_response",
    "queue_age_exceeded",
    "link_revoked",
    "credentials_rotated",
    "installation_revoked",
    "provider_delivery_failed",
    "retry_after_exceeds_queue_age",
    "other",
]
DIAGNOSTIC_ERROR_CODES = frozenset(get_args(DiagnosticErrorCode)) - {"other"}
