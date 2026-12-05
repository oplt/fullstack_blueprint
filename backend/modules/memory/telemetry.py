"""Prometheus metrics for the memory module.

Metrics must never carry raw memory content, prompts, credentials or other
sensitive personal data. Labels are restricted to bounded operational values.
"""

from prometheus_client import Counter, Gauge, Histogram

memory_add_success = Counter("memory_add_success_total", "Successful memory writes")
memory_add_failure = Counter("memory_add_failure_total", "Failed memory writes")
memory_search_success = Counter("memory_search_success_total", "Successful memory searches")
memory_search_failure = Counter("memory_search_failure_total", "Failed memory searches")
memory_search_latency_ms = Histogram(
    "memory_search_latency_ms",
    "Memory search latency in milliseconds",
    buckets=(5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000),
)
retrieved_memory_count = Counter(
    "retrieved_memory_count_total",
    "Memories returned from recall",
)
rejected_memory_count = Counter(
    "rejected_memory_count_total",
    "Memories rejected by policy",
    ["reason"],
)
mem0_unavailable_count = Counter("mem0_unavailable_count_total", "Mem0 unavailable events")

# Semantic extraction pipeline.
memory_extraction_success = Counter(
    "memory_extraction_success_total", "Successful semantic extraction runs"
)
memory_extraction_failure = Counter(
    "memory_extraction_failure_total", "Failed semantic extraction model calls"
)
memory_extraction_fallback = Counter(
    "memory_extraction_fallback_total",
    "Extraction runs that used the deterministic fallback",
)
memory_extraction_retry = Counter(
    "memory_extraction_retry_total", "Memory extraction provider retries"
)
memory_extraction_invalid_output = Counter(
    "memory_extraction_invalid_output_total",
    "Invalid structured extraction output or candidates",
)
memory_candidates_emitted = Counter(
    "memory_candidates_emitted_total",
    "Validated memory candidates emitted by extraction",
)
memory_extraction_latency_ms = Histogram(
    "memory_extraction_latency_ms",
    "Memory extraction latency in milliseconds",
    buckets=(10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000),
)
memory_extraction_provider_latency_ms = Histogram(
    "memory_extraction_provider_latency_ms",
    "Individual extraction provider call latency in milliseconds",
    buckets=(10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000),
)
memory_extraction_tokens = Counter(
    "memory_extraction_tokens_total",
    "Provider-reported extraction tokens",
    ["direction"],
)
memory_search_partial = Counter(
    "memory_search_partial_total", "Memory searches with at least one degraded channel"
)

# Consolidation.
memory_duplicate_count = Counter(
    "memory_duplicate_count_total",
    "Memory candidates skipped as exact or semantic duplicates",
)
memory_consolidation_operations = Counter(
    "memory_consolidation_operations_total",
    "Consolidation decisions by operation",
    ["operation"],
)
memory_consolidation_failure = Counter(
    "memory_consolidation_failure_total", "Failed consolidation operations"
)

# Retrieval ranking.
memory_retrieval_ranked = Counter("memory_retrieval_ranked_total", "Memories ranked for retrieval")
memory_context_truncated = Counter(
    "memory_context_truncated_total",
    "Retrieved memories dropped by the context token budget",
)
memory_purge_failed = Counter(
    "memory_purge_failed_total", "Memory provider purge attempts needing retry"
)
memory_purge_pending = Gauge(
    "memory_purge_pending", "Memory registry tombstones awaiting provider purge"
)
memory_approval_uncertain_pending = Gauge(
    "memory_approval_uncertain_pending",
    "Memory approvals left uncertain or awaiting operator reconciliation",
)
