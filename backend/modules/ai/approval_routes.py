"""HTTP boundary for durable assistant approvals."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.modules.ai.approval_service import AssistantApprovalService
from backend.modules.identity.dependencies import get_current_principal
from backend.modules.identity.public import Principal

router = APIRouter()


class AssistantApprovalDecision(BaseModel):
    approved: bool


class AssistantApprovalResponse(BaseModel):
    run_id: str
    status: str
    approval_id: str
    output_text: str | None = None
    sources: list[dict[str, Any]] = []
    receipts: list[dict[str, Any]] = []
    revision: int | None = None
    error_code: str | None = None


class AssistantApprovalPreview(BaseModel):
    run_id: str
    approval_id: str
    tool_identifier: str
    tool_version: int
    parameters: dict[str, Any]
    expires_at: datetime


@router.get("/runs/{run_id}/approvals/{approval_id}", response_model=AssistantApprovalPreview)
async def preview_assistant_approval(
    run_id: str, approval_id: str, current_user: Principal = Depends(get_current_principal)
):
    return await AssistantApprovalService(current_user).preview(
        run_id=run_id, approval_id=approval_id
    )


@router.post(
    "/runs/{run_id}/approvals/{approval_id}",
    response_model=AssistantApprovalResponse,
)
async def decide_assistant_approval(
    run_id: str,
    approval_id: str,
    payload: AssistantApprovalDecision,
    current_user: Principal = Depends(get_current_principal),
):
    outcome = await AssistantApprovalService(current_user).decide(
        run_id=run_id,
        approval_id=approval_id,
        approved=payload.approved,
    )
    return AssistantApprovalResponse(
        run_id=run_id,
        status=outcome.status,
        approval_id=outcome.approval_id,
        output_text=outcome.output_text,
        sources=outcome.sources,
        receipts=outcome.receipts,
        revision=outcome.revision,
        error_code=outcome.error_code,
    )
