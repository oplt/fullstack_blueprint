"""Resume model-aware RAG reindexing without deleting documents.

Run after changing RAG embedding settings. Documents whose active revision
does not match the configured embedding model are re-ingested through the
normal DocumentIngestionService path.
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from backend.core.db.session import SessionLocal
from backend.modules.rag.config import RagConfig
from backend.modules.rag.embedding_registry import resolve_embedding_spec
from backend.modules.rag.indexing import EmbeddingIndexService
from backend.modules.rag.ingestion import DocumentIngestionService

logger = logging.getLogger(__name__)


async def _run(*, dry_run: bool, batch_size: int, max_documents: int | None) -> None:
    config = RagConfig.from_settings()
    spec = resolve_embedding_spec(config)
    processed: set[str] = set()
    total = 0
    async with SessionLocal() as db:
        model = await EmbeddingIndexService(db).get_or_create_model(spec)
        await db.commit()
        while max_documents is None or total < max_documents:
            remaining = (
                batch_size if max_documents is None else min(batch_size, max_documents - total)
            )
            documents = await DocumentIngestionService(
                db, config
            ).repo.list_documents_needing_embedding_reindex(
                embedding_model_id=model.id,
                limit=remaining,
            )
            documents = [document for document in documents if document.id not in processed]
            if not documents:
                break
            for document in documents:
                processed.add(document.id)
                total += 1
                logger.info(
                    "%s %s",
                    "would reindex" if dry_run else "reindexing",
                    document.id,
                )
                if not dry_run:
                    try:
                        await DocumentIngestionService(db, config).index_document(
                            document_id=document.id,
                            user_id=document.user_id,
                        )
                    except Exception as exc:
                        await db.rollback()
                        logger.warning(
                            "reindex failed document=%s type=%s error=%s",
                            document.id,
                            type(exc).__name__,
                            exc,
                        )
    logger.info("processed %s document(s) for model %s", total, spec.key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--batch-size", type=int, default=25)
    parser.add_argument("--max-documents", type=int, default=None)
    args = parser.parse_args()
    asyncio.run(
        _run(
            dry_run=args.dry_run,
            batch_size=max(1, args.batch_size),
            max_documents=args.max_documents,
        )
    )


if __name__ == "__main__":
    main()
