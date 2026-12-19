"""Meeting intelligence API."""

from __future__ import annotations

from typing import NoReturn

from backend.core.db.dependencies import get_db
from backend.modules.identity.dependencies import (
    get_authorized_organization_id,
    get_current_principal,
)
from backend.modules.identity.public import Principal
from backend.modules.meetings.schemas import (
    ActionProposalResponse,
    AnalyzeResponse,
    ApproveActionsRequest,
    AskMeetingRequest,
    AskMeetingResponse,
    DecisionResponse,
    ExecuteActionsRequest,
    ExecuteActionsResponse,
    MeetingAbortRequest,
    MeetingActionUpdate,
    MeetingAnalysisRunResponse,
    MeetingCreate,
    MeetingDetail,
    MeetingListResponse,
    MeetingResponse,
    MeetingStartRequest,
    MeetingTranscriptPatch,
    ParticipantCreate,
    ParticipantResponse,
)
from backend.modules.meetings.service import MeetingsService
from backend.modules.speech.provider import SpeechError
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


def _service(db: AsyncSession) -> MeetingsService:
    return MeetingsService(db)


def _raise(exc: SpeechError) -> NoReturn:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("", response_model=MeetingResponse, status_code=201)
async def create_meeting(
    payload: MeetingCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingResponse:
    try:
        return await _service(db).create(
            user_id=current_user.id,
            organization_id=organization_id,
            payload=payload,
        )
    except SpeechError as exc:
        _raise(exc)


@router.get("", response_model=MeetingListResponse)
async def list_meetings(
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> MeetingListResponse:
    items, total = await _service(db).list(
        current_user.id,
        limit=limit,
        offset=offset,
        status=status,
        organization_id=organization_id,
    )
    return MeetingListResponse(items=items, total=total)


@router.get("/{meeting_id}", response_model=MeetingDetail)
async def get_meeting(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingDetail:
    try:
        return await _service(db).get(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)


@router.delete("/{meeting_id}", status_code=204)
async def delete_meeting(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> None:
    try:
        await _service(db).delete(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/start", response_model=MeetingResponse)
async def start_meeting(
    meeting_id: str,
    payload: MeetingStartRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingResponse:
    try:
        return await _service(db).start(
            meeting_id,
            current_user.id,
            organization_id,
            consent_acknowledged=payload.consent_acknowledged,
        )
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/abort", response_model=MeetingResponse)
async def abort_meeting(
    meeting_id: str,
    payload: MeetingAbortRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingResponse:
    try:
        return await _service(db).abort(
            meeting_id,
            current_user.id,
            organization_id,
            delete_audio=payload.delete_audio,
        )
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/stop", response_model=MeetingResponse)
async def stop_meeting(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingResponse:
    try:
        return await _service(db).stop(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)


@router.patch("/{meeting_id}/transcript")
async def revise_meeting_transcript(
    meeting_id: str,
    payload: MeetingTranscriptPatch,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> dict:
    try:
        return await _service(db).revise_transcript(
            meeting_id, current_user.id, organization_id, payload
        )
    except SpeechError as exc:
        _raise(exc)


@router.get("/{meeting_id}/transcript")
async def get_meeting_transcript(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> dict:
    try:
        return await _service(db).transcript(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/analyze", response_model=AnalyzeResponse)
async def analyze_meeting(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> AnalyzeResponse:
    """Queue analysis for legacy clients; previous results stay visible."""

    try:
        service = _service(db)
        run = await service.create_analysis_run(meeting_id, current_user.id, organization_id)
        detail = await service.get(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)
    return AnalyzeResponse(
        meeting_id=detail.id,
        summary=detail.summary or "",
        decisions=detail.decisions,
        actions=detail.actions,
        analysis_run_id=run.id,
        analysis_status=run.status,
    )


@router.post(
    "/{meeting_id}/analysis",
    response_model=MeetingAnalysisRunResponse,
    status_code=202,
)
async def queue_analysis(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingAnalysisRunResponse:
    try:
        run = await _service(db).create_analysis_run(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)
    return MeetingAnalysisRunResponse.model_validate(run)


@router.post(
    "/{meeting_id}/analysis/retry",
    response_model=MeetingAnalysisRunResponse,
    status_code=202,
)
async def retry_analysis(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingAnalysisRunResponse:
    try:
        run = await _service(db).create_analysis_run(
            meeting_id, current_user.id, organization_id, force=True
        )
    except SpeechError as exc:
        _raise(exc)
    return MeetingAnalysisRunResponse.model_validate(run)


@router.get("/{meeting_id}/analysis", response_model=MeetingAnalysisRunResponse)
async def latest_analysis_status(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingAnalysisRunResponse:
    try:
        run = await _service(db).latest_analysis_run(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)
    if run is None:
        raise HTTPException(status_code=404, detail="Meeting analysis run not found")
    return MeetingAnalysisRunResponse.model_validate(run)


@router.get("/{meeting_id}/analysis/{run_id}", response_model=MeetingAnalysisRunResponse)
async def analysis_status(
    meeting_id: str,
    run_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingAnalysisRunResponse:
    try:
        run = await _service(db).get_analysis_run(
            meeting_id, run_id, current_user.id, organization_id
        )
    except SpeechError as exc:
        _raise(exc)
    return MeetingAnalysisRunResponse.model_validate(run)


@router.post(
    "/{meeting_id}/analysis/{run_id}/cancel",
    response_model=MeetingAnalysisRunResponse,
)
async def cancel_analysis(
    meeting_id: str,
    run_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> MeetingAnalysisRunResponse:
    try:
        run = await _service(db).cancel_analysis_run(
            meeting_id, run_id, current_user.id, organization_id
        )
    except SpeechError as exc:
        _raise(exc)
    return MeetingAnalysisRunResponse.model_validate(run)


@router.get("/{meeting_id}/decisions", response_model=list[DecisionResponse])
async def list_decisions(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> list[DecisionResponse]:
    try:
        detail = await _service(db).get(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)
    return detail.decisions


@router.get("/{meeting_id}/actions", response_model=list[ActionProposalResponse])
async def list_actions(
    meeting_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> list[ActionProposalResponse]:
    try:
        detail = await _service(db).get(meeting_id, current_user.id, organization_id)
    except SpeechError as exc:
        _raise(exc)
    return detail.actions


@router.post("/{meeting_id}/actions/approve", response_model=list[ActionProposalResponse])
async def approve_actions(
    meeting_id: str,
    payload: ApproveActionsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> list[ActionProposalResponse]:
    try:
        return await _service(db).approve(
            meeting_id,
            current_user.id,
            payload.action_ids,
            organization_id,
            expected_revisions=payload.expected_revisions,
        )
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/actions/decline", response_model=list[ActionProposalResponse])
async def decline_actions(
    meeting_id: str,
    payload: ApproveActionsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> list[ActionProposalResponse]:
    try:
        return await _service(db).decline(
            meeting_id,
            current_user.id,
            payload.action_ids,
            organization_id,
            expected_revisions=payload.expected_revisions,
        )
    except SpeechError as exc:
        _raise(exc)


@router.patch(
    "/{meeting_id}/actions/{action_id}",
    response_model=ActionProposalResponse,
)
async def update_action(
    meeting_id: str,
    action_id: str,
    payload: MeetingActionUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> ActionProposalResponse:
    try:
        return await _service(db).update_action(
            meeting_id,
            action_id,
            current_user.id,
            payload,
            organization_id,
        )
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/actions/execute", response_model=ExecuteActionsResponse)
async def execute_actions(
    meeting_id: str,
    payload: ExecuteActionsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> ExecuteActionsResponse:
    try:
        return await _service(db).execute(
            meeting_id,
            current_user,
            payload.action_ids,
            payload.idempotency_key,
            organization_id,
            expected_revisions=payload.expected_revisions,
        )
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/ask", response_model=AskMeetingResponse)
async def ask_meeting(
    meeting_id: str,
    payload: AskMeetingRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> AskMeetingResponse:
    try:
        return await _service(db).ask(
            meeting_id, current_user.id, payload.question, organization_id
        )
    except SpeechError as exc:
        _raise(exc)


@router.post("/{meeting_id}/participants", response_model=ParticipantResponse, status_code=201)
async def add_participant(
    meeting_id: str,
    payload: ParticipantCreate,
    db: AsyncSession = Depends(get_db),
    current_user: Principal = Depends(get_current_principal),
    organization_id: str | None = Depends(get_authorized_organization_id),
) -> ParticipantResponse:
    try:
        return await _service(db).add_participant(
            meeting_id, current_user.id, payload, organization_id
        )
    except SpeechError as exc:
        _raise(exc)
