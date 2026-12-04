"""Low-cardinality messaging metrics. Never label by user, phone or message text."""

from prometheus_client import Counter, Gauge, Histogram

messaging_events_total = Counter(
    "messaging_events_total",
    "Webhook events by bounded outcome",
    labelnames=("outcome",),
)
messaging_queue_claims_total = Counter(
    "messaging_queue_claims_total",
    "Durable messaging jobs claimed by a worker",
)
messaging_inference_latency_ms = Histogram(
    "messaging_inference_latency_ms",
    "Messaging AI generation latency in milliseconds",
    buckets=(50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000),
)
messaging_delivery_latency_ms = Histogram(
    "messaging_delivery_latency_ms",
    "Provider delivery latency in milliseconds",
    buckets=(50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000),
)
messaging_failures_total = Counter(
    "messaging_failures_total",
    "Messaging failures by bounded stage",
    labelnames=("stage",),
)
messaging_uncertain_total = Counter(
    "messaging_uncertain_total",
    "Messages that may have reached a provider and are never automatically resent",
)
messaging_cleanup_total = Counter(
    "messaging_cleanup_total",
    "Messaging cleanup rows removed",
    labelnames=("kind",),
)
messaging_worker_heartbeat_total = Counter(
    "messaging_worker_heartbeat_total",
    "Messaging worker heartbeat writes",
)


messaging_queue_depth = Gauge(
    "messaging_queue_depth", "Jobs by bounded processing state", ("status",)
)
messaging_oldest_pending_seconds = Gauge(
    "messaging_oldest_pending_seconds", "Age of oldest pending job"
)
messaging_oldest_ready_seconds = Gauge(
    "messaging_oldest_ready_seconds", "Age of oldest due ready-to-send job"
)
messaging_receipt_lag_seconds = Gauge(
    "messaging_receipt_lag_seconds", "Age of oldest unapplied receipt"
)
messaging_queue_wait_ms = Histogram(
    "messaging_queue_wait_ms",
    "Time from job admission to worker claim",
    buckets=(10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000),
)
