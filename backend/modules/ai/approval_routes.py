"""HTTP boundary for durable assistant approvals."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.modules.ai.approval_service import AssistantApprovalService
from backend.modules.identity.dependencies import get_current_user
from backend.modules.identity.models import User

router = APIRouter()


class AssistantApprovalDecision(BaseModel):
    approved: bool


class AssistantApprovalResponse(BaseModel):
    status: str
    approval_id: str
    output_text: str | None = None


@router.post(
    "/runs/{run_id}/approvals/{approval_id}",
    response_model=AssistantApprovalResponse,
)
async def decide_assistant_approval(
    run_id: str,
    approval_id: str,
    payload: AssistantApprovalDecision,
    current_user: User = Depends(get_current_user),
):
    status, decided_id, output_text = await AssistantApprovalService(current_user).decide(
        run_id=run_id,
        approval_id=approval_id,
        approved=payload.approved,
    )
    return AssistantApprovalResponse(status=status, approval_id=decided_id, output_text=output_text)
