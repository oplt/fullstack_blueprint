from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.modules.ai.document_service import configured_retrieval
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.repository import AiRepository
from backend.modules.identity.public import Principal


class AiOverviewService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = AiRepository(db)

    async def get_overview(self, user: Principal):
        templates, runs, datasets = await self.repo.overview_summaries(user.id)
        documents = []
        if settings.RAG_ENABLED:
            documents = await configured_retrieval(self.db).documents.list_document_summary(user.id)
        return {
            "providers": AiModelGateway.list_provider_descriptors(),
            "prompt_templates": templates,
            "recent_runs": runs,
            "documents": documents,
            "datasets": datasets,
        }
