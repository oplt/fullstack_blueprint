from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.pagination import DEFAULT_PAGE_LIMIT, list_scalars
from backend.modules.ai.document_service import AiDocumentService
from backend.modules.ai.gateway import AiModelGateway
from backend.modules.ai.models import AiEvaluationDataset, AiPromptTemplate, AiRun
from backend.modules.ai.runs import AiRunService
from backend.modules.identity.models import User


class AiOverviewService:
    def __init__(self, db: AsyncSession):
        self.ai = AiRunService(db)
        self.documents = AiDocumentService(db)

    async def get_overview(self, user: User):
        # Keep statements sequential: one AsyncSession cannot execute concurrently.
        # `list_scalars` skips the COUNT query because these summaries discard totals.
        prompt_templates = await list_scalars(
            self.ai.db,
            select(AiPromptTemplate)
            .where(AiPromptTemplate.user_id == user.id)
            .order_by(AiPromptTemplate.updated_at.desc()),
            limit=DEFAULT_PAGE_LIMIT,
        )
        recent_runs = await list_scalars(
            self.ai.db,
            select(AiRun)
            .where(AiRun.user_id == user.id)
            .order_by(AiRun.created_at.desc()),
            limit=10,
        )
        documents = []
        if settings.RAG_ENABLED:
            documents, _ = await self.documents.list_documents(
                user, limit=DEFAULT_PAGE_LIMIT, offset=0
            )
        datasets = await list_scalars(
            self.ai.db,
            select(AiEvaluationDataset)
            .where(AiEvaluationDataset.user_id == user.id)
            .order_by(AiEvaluationDataset.updated_at.desc()),
            limit=DEFAULT_PAGE_LIMIT,
        )
        return {
            "providers": AiModelGateway.list_provider_descriptors(),
            "prompt_templates": prompt_templates,
            "recent_runs": recent_runs,
            "documents": documents,
            "datasets": datasets,
        }
