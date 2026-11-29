"""Process-local resource budgets, isolated to each API or worker event loop.

Deployment capacity multiplies these limits by API/worker process counts.
"""

import asyncio
from typing import Any, Literal, cast

from backend.core.config import settings


def resource_budget(resource: Literal["database", "embedding", "reranking"]) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    budgets = getattr(loop, "_rag_resource_budgets", None)
    if budgets is None:
        capacity = min(
            settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW,
            settings.DB_WORKER_POOL_SIZE + settings.DB_WORKER_MAX_OVERFLOW,
        )
        budgets = {
            "database": asyncio.Semaphore(max(1, capacity - 1)),
            "embedding": asyncio.Semaphore(max(1, settings.RAG_EMBEDDING_BATCH_CONCURRENCY)),
            "reranking": asyncio.Semaphore(max(1, settings.RAG_RETRIEVAL_BRANCH_CONCURRENCY)),
        }
        cast(Any, loop)._rag_resource_budgets = budgets
    return budgets[resource]
