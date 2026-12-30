from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import (
    CurrentUser,
    get_current_user,
    get_service_workspace,
    get_session,
    get_workspace,
)
from ..schemas_voice import (
    CallDetailOut,
    CallOut,
    EndCallIn,
    StartCallIn,
    StartCallOut,
    TranscriptOut,
    TurnIn,
    TurnOut,
    VoiceMetricsOut,
    VoiceSettingsIn,
    VoiceSettingsOut,
)
from ..services import voice as voice_service

router = APIRouter(tags=["voice"])


def _settings_out(row: dict) -> VoiceSettingsOut:
    return VoiceSettingsOut(
        enabled=bool(row["enabled"]), greeting=row["greeting"], voice=row["voice"],
        language=row["language"], recording_disclosure=row["recording_disclosure"],
        require_consent=bool(row["require_consent"]), transfer_number=row.get("transfer_number"),
        max_call_seconds=int(row["max_call_seconds"]),
    )


# ---------------------------------------------------------------------------
# Workspace settings (user)
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/voice/settings", response_model=VoiceSettingsOut)
def get_voice_settings(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> VoiceSettingsOut:
    return _settings_out(voice_service.get_settings(session, str(workspace_id)))


@router.put("/workspaces/{workspace_id}/voice/settings", response_model=VoiceSettingsOut)
def put_voice_settings(
    workspace_id: UUID,
    payload: VoiceSettingsIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> VoiceSettingsOut:
    row = voice_service.upsert_settings(
        session, organization_id=str(workspace["organization_id"]),
        workspace_id=str(workspace_id), **payload.model_dump(exclude_unset=True),
    )
    return _settings_out(row)


# ---------------------------------------------------------------------------
# Call logs and metrics (user)
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/voice/calls", response_model=list[CallOut])
def list_calls(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[CallOut]:
    return [CallOut(**c) for c in voice_service.list_calls(session, str(workspace_id))]


@router.get("/voice/calls/{call_id}", response_model=CallDetailOut)
def get_call(
    call_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> CallDetailOut:
    call = voice_service.get_call(session, str(call_id))
    if call is None:
        raise HTTPException(status_code=404, detail="Call not found")
    transcript = voice_service.list_transcript(session, str(call_id))
    return CallDetailOut(**call, transcript=[TranscriptOut(**t) for t in transcript])


@router.get("/workspaces/{workspace_id}/voice/metrics", response_model=VoiceMetricsOut)
def metrics(
    workspace_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> VoiceMetricsOut:
    return VoiceMetricsOut(**voice_service.voice_metrics(session, str(workspace_id), days))


# ---------------------------------------------------------------------------
# Worker endpoints (service token, not a user session)
# ---------------------------------------------------------------------------


@router.post("/workspaces/{workspace_id}/voice/calls", response_model=StartCallOut, status_code=201)
def start_call(
    workspace_id: UUID,
    payload: StartCallIn,
    service: dict = Depends(get_service_workspace),
    session: Session = Depends(get_session),
) -> StartCallOut:
    try:
        result = voice_service.start_call(
            session,
            organization_id=service["organization_id"],
            workspace_id=service["id"],
            from_number=payload.from_number,
            to_number=payload.to_number,
            provider_call_id=payload.provider_call_id,
            provider=payload.provider,
        )
    except voice_service.VoiceError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return StartCallOut(
        call_id=result["call"]["id"], greeting=result["greeting"], voice=result["voice"],
        language=result["language"], consent=result["consent"],
    )


@router.post("/workspaces/{workspace_id}/voice/calls/{call_id}/turns", response_model=TurnOut)
def voice_turn(
    workspace_id: UUID,
    call_id: UUID,
    payload: TurnIn,
    service: dict = Depends(get_service_workspace),
    session: Session = Depends(get_session),
) -> TurnOut:
    try:
        result = voice_service.voice_turn(
            session, call_id=str(call_id), caller_text=payload.caller_text,
            ttfa_ms=payload.ttfa_ms, turn_ms=payload.turn_ms, consent=payload.consent,
        )
    except voice_service.VoiceNotFound:
        raise HTTPException(status_code=404, detail="Call not found")
    except voice_service.VoiceError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return TurnOut(
        reply=result["reply"], ended=result["ended"], outcome=result["outcome"],
        handoff=result["handoff"], appointment_id=result.get("appointment_id"),
    )


@router.post("/workspaces/{workspace_id}/voice/calls/{call_id}/end", response_model=CallOut)
def end_call(
    workspace_id: UUID,
    call_id: UUID,
    payload: EndCallIn,
    service: dict = Depends(get_service_workspace),
    session: Session = Depends(get_session),
) -> CallOut:
    try:
        call = voice_service.end_call(
            session, call_id=str(call_id), outcome=payload.outcome,
            duration_seconds=payload.duration_seconds, error=payload.error,
        )
    except voice_service.VoiceNotFound:
        raise HTTPException(status_code=404, detail="Call not found")
    except voice_service.VoiceError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return CallOut(**call)
