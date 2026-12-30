from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..deps import CurrentUser, get_current_user, get_session, get_workspace
from ..schemas_leads import (
    AppointmentIn,
    AppointmentOut,
    AvailabilityOut,
    BookingSettingsIn,
    BookingSettingsOut,
    CriterionIn,
    CriterionOut,
    LeadConversationDetailOut,
    LeadConversationOut,
    LeadMessageIn,
    LeadMessageOut,
    LeadOut,
    LeadReplyOut,
    RescheduleIn,
)
from ..services import booking, leads as leads_service

router = APIRouter(tags=["leads"])


# ---------------------------------------------------------------------------
# Qualification criteria
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/lead-criteria", response_model=list[CriterionOut])
def list_criteria(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[CriterionOut]:
    return [CriterionOut(**c) for c in leads_service.list_criteria(session, str(workspace_id), active_only=False)]


@router.post("/workspaces/{workspace_id}/lead-criteria", response_model=CriterionOut, status_code=201)
def upsert_criterion(
    workspace_id: UUID,
    payload: CriterionIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> CriterionOut:
    row = leads_service.upsert_criterion(
        session, organization_id=str(workspace["organization_id"]), workspace_id=str(workspace_id),
        key=payload.key, question=payload.question, required=payload.required, weight=payload.weight,
    )
    return CriterionOut(**row)


@router.delete("/lead-criteria/{criterion_id}", status_code=204)
def delete_criterion(
    criterion_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> None:
    try:
        leads_service.delete_criterion(session, str(criterion_id))
    except leads_service.LeadNotFound:
        raise HTTPException(status_code=404, detail="Criterion not found")


# ---------------------------------------------------------------------------
# Leads and conversations
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/leads", response_model=list[LeadOut])
def list_leads(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[LeadOut]:
    return [LeadOut(**l) for l in leads_service.list_leads(session, str(workspace_id), status)]


@router.get("/leads/{lead_id}", response_model=LeadOut)
def get_lead(
    lead_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> LeadOut:
    lead = leads_service.get_lead(session, str(lead_id))
    if lead is None:
        raise HTTPException(status_code=404, detail="Lead not found")
    return LeadOut(**lead)


@router.post("/workspaces/{workspace_id}/leads/message", response_model=LeadReplyOut, status_code=201)
def send_lead_message(
    workspace_id: UUID,
    payload: LeadMessageIn,
    user: CurrentUser = Depends(get_current_user),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> LeadReplyOut:
    """Website chat widget channel: one message in, one qualifier reply out."""
    try:
        result = leads_service.handle_lead_message(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            content=payload.message,
            channel="widget",
            phone=payload.phone,
            email=payload.email,
            name=payload.name,
            conversation_id=str(payload.conversation_id) if payload.conversation_id else None,
        )
    except leads_service.LeadNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return LeadReplyOut(
        conversation=LeadConversationOut(**result["conversation"]),
        lead=LeadOut(**result["lead"]),
        reply=result["reply"],
        offered_slots=result["offered_slots"],
        appointment=AppointmentOut(**result["appointment"]) if result["appointment"] else None,
    )


@router.get("/workspaces/{workspace_id}/lead-conversations", response_model=list[LeadConversationOut])
def list_conversations(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[LeadConversationOut]:
    return [LeadConversationOut(**c) for c in leads_service.list_conversations(session, str(workspace_id))]


@router.get("/lead-conversations/{conversation_id}", response_model=LeadConversationDetailOut)
def get_conversation(
    conversation_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> LeadConversationDetailOut:
    conversation = leads_service.get_conversation(session, str(conversation_id))
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    messages = leads_service.list_messages(session, str(conversation_id))
    return LeadConversationDetailOut(**conversation, messages=[LeadMessageOut(**m) for m in messages])


# ---------------------------------------------------------------------------
# Availability, booking settings and appointments
# ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/booking-settings", response_model=BookingSettingsOut)
def get_booking_settings(
    workspace_id: UUID,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> BookingSettingsOut:
    settings = booking.get_settings(session, str(workspace_id))
    return BookingSettingsOut(
        timezone=settings["timezone"], slot_minutes=settings["slot_minutes"],
        buffer_minutes=settings["buffer_minutes"], lead_time_minutes=settings["lead_time_minutes"],
        working_hours=settings["working_hours"], holidays=settings["holidays"],
    )


@router.put("/workspaces/{workspace_id}/booking-settings", response_model=BookingSettingsOut)
def put_booking_settings(
    workspace_id: UUID,
    payload: BookingSettingsIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> BookingSettingsOut:
    try:
        settings = booking.upsert_settings(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            timezone=payload.timezone,
            slot_minutes=payload.slot_minutes,
            buffer_minutes=payload.buffer_minutes,
            lead_time_minutes=payload.lead_time_minutes,
            working_hours=payload.working_hours,
            holidays=payload.holidays,
        )
    except booking.BookingError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return BookingSettingsOut(
        timezone=settings["timezone"], slot_minutes=settings["slot_minutes"],
        buffer_minutes=settings["buffer_minutes"], lead_time_minutes=settings["lead_time_minutes"],
        working_hours=settings["working_hours"], holidays=settings["holidays"],
    )


@router.get("/workspaces/{workspace_id}/availability", response_model=AvailabilityOut)
def availability(
    workspace_id: UUID,
    days: int = Query(default=7, ge=1, le=30),
    limit: int = Query(default=10, ge=1, le=50),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> AvailabilityOut:
    settings = booking.get_settings(session, str(workspace_id))
    slots = booking.available_slots(session, str(workspace_id), days=days, limit=limit)
    return AvailabilityOut(timezone=settings["timezone"], slots=slots)


@router.get("/workspaces/{workspace_id}/appointments", response_model=list[AppointmentOut])
def list_appointments(
    workspace_id: UUID,
    status: str | None = Query(default=None),
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> list[AppointmentOut]:
    return [AppointmentOut(**a) for a in booking.list_appointments(session, str(workspace_id), status)]


@router.post("/workspaces/{workspace_id}/appointments", response_model=AppointmentOut, status_code=201)
def create_appointment(
    workspace_id: UUID,
    payload: AppointmentIn,
    workspace: dict = Depends(get_workspace),
    session: Session = Depends(get_session),
) -> AppointmentOut:
    try:
        appointment = booking.book_appointment(
            session,
            organization_id=str(workspace["organization_id"]),
            workspace_id=str(workspace_id),
            starts_at=payload.starts_at,
            lead_id=str(payload.lead_id) if payload.lead_id else None,
            conversation_id=str(payload.conversation_id) if payload.conversation_id else None,
            contact_name=payload.contact_name,
            contact_phone=payload.contact_phone,
            contact_email=payload.contact_email,
            notes=payload.notes,
            idempotency_key=payload.idempotency_key,
        )
    except booking.BookingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except booking.BookingError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return AppointmentOut(**appointment)


@router.post("/appointments/{appointment_id}/reschedule", response_model=AppointmentOut)
def reschedule_appointment(
    appointment_id: UUID,
    payload: RescheduleIn,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AppointmentOut:
    try:
        appointment = booking.reschedule_appointment(session, str(appointment_id), payload.starts_at)
    except booking.BookingNotFound:
        raise HTTPException(status_code=404, detail="Appointment not found")
    except booking.BookingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except booking.BookingError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return AppointmentOut(**appointment)


@router.post("/appointments/{appointment_id}/cancel", response_model=AppointmentOut)
def cancel_appointment(
    appointment_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> AppointmentOut:
    try:
        appointment = booking.cancel_appointment(session, str(appointment_id))
    except booking.BookingNotFound:
        raise HTTPException(status_code=404, detail="Appointment not found")
    return AppointmentOut(**appointment)
