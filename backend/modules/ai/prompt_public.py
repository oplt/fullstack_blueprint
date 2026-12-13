"""Owner-checked prompt settings for document answer generation."""

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.pagination import MAX_PAGE_LIMIT
from backend.modules.ai.repository import AiRepository

__all__ = ["PromptSettings", "selected_prompt"]


@dataclass(frozen=True, slots=True)
class PromptSettings:
    template_id: str
    version_id: str
    provider_key: str
    model_name: str
    system_prompt: str
    temperature: float
    input_cost_per_million: int
    output_cost_per_million: int


async def selected_prompt(
    db: AsyncSession, user_id: str, template_key: str
) -> PromptSettings | None:
    repo = AiRepository(db)
    template = await repo.get_prompt_template_by_key_for_user(user_id, template_key)
    if template is None:
        return None
    versions, _ = await repo.list_prompt_versions(template.id, limit=MAX_PAGE_LIMIT, offset=0)
    version = next((item for item in versions if item.id == template.active_version_id), None)
    if version is None:
        version = next((item for item in versions if item.is_published), None)
    if version is None and versions:
        version = versions[0]
    if version is None:
        return None
    return PromptSettings(
        template_id=template.id,
        version_id=version.id,
        provider_key=version.provider_key,
        model_name=version.model_name,
        system_prompt=version.system_prompt,
        temperature=version.temperature,
        input_cost_per_million=version.input_cost_per_million,
        output_cost_per_million=version.output_cost_per_million,
    )
