"""Calendar and appointment booking.

Availability is computed from the workspace's own settings (timezone, working
hours, holidays, slot length) minus the appointments that already exist. The
double-booking guarantee does not rely on this code being correct: a BEFORE
INSERT/UPDATE trigger on public.appointments takes a per-workspace advisory
lock and refuses any overlapping active appointment (SQLSTATE 23P01), even
under concurrent requests.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULT_WORKING_HOURS = {
    "mon": [["09:00", "18:00"]],
    "tue": [["09:00", "18:00"]],
    "wed": [["09:00", "18:00"]],
    "thu": [["09:00", "18:00"]],
    "fri": [["09:00", "18:00"]],
}


class BookingError(Exception):
    pass


class BookingNotFound(BookingError):
    pass


class BookingConflict(BookingError):
    pass


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def get_settings(session: Session, workspace_id: str) -> dict[str, Any]:
    row = session.execute(
        text("select * from public.booking_settings where workspace_id = :ws"), {"ws": str(workspace_id)}
    ).mappings().first()
    if row:
        return dict(row)
    return {
        "workspace_id": str(workspace_id),
        "timezone": "Asia/Kolkata",
        "slot_minutes": 30,
        "buffer_minutes": 0,
        "lead_time_minutes": 30,
        "working_hours": DEFAULT_WORKING_HOURS,
        "holidays": [],
    }


def upsert_settings(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    timezone: str | None = None,
    slot_minutes: int | None = None,
    buffer_minutes: int | None = None,
    lead_time_minutes: int | None = None,
    working_hours: dict | None = None,
    holidays: list | None = None,
) -> dict[str, Any]:
    import json

    current = get_settings(session, workspace_id)
    tz_name = timezone or current["timezone"]
    try:
        ZoneInfo(tz_name)
    except Exception as exc:
        raise BookingError(f"unknown timezone {tz_name!r}") from exc

    row = session.execute(
        text(
            "insert into public.booking_settings "
            "(workspace_id, organization_id, timezone, slot_minutes, buffer_minutes, lead_time_minutes, "
            " working_hours, holidays, updated_at) "
            "values (:ws, :org, :tz, :slot, :buffer, :lead, cast(:hours as jsonb), cast(:holidays as jsonb), now()) "
            "on conflict (workspace_id) do update set "
            "  timezone = excluded.timezone, slot_minutes = excluded.slot_minutes, "
            "  buffer_minutes = excluded.buffer_minutes, lead_time_minutes = excluded.lead_time_minutes, "
            "  working_hours = excluded.working_hours, holidays = excluded.holidays, updated_at = now() "
            "returning *"
        ),
        {
            "ws": str(workspace_id), "org": str(organization_id), "tz": tz_name,
            "slot": slot_minutes or current["slot_minutes"],
            "buffer": buffer_minutes if buffer_minutes is not None else current["buffer_minutes"],
            "lead": lead_time_minutes if lead_time_minutes is not None else current["lead_time_minutes"],
            "hours": json.dumps(working_hours if working_hours is not None else current["working_hours"]),
            "holidays": json.dumps(holidays if holidays is not None else current["holidays"]),
        },
    ).mappings().one()
    return dict(row)


# ---------------------------------------------------------------------------
# Availability
# ---------------------------------------------------------------------------


def _parse_hhmm(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def _busy_ranges(session: Session, workspace_id: str, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    rows = session.execute(
        text(
            "select starts_at, ends_at from public.appointments "
            "where workspace_id = :ws and status in ('scheduled', 'confirmed') "
            "and starts_at < :end and ends_at > :start"
        ),
        {"ws": str(workspace_id), "start": start, "end": end},
    ).all()
    return [(r[0], r[1]) for r in rows]


def available_slots(
    session: Session,
    workspace_id: str,
    *,
    now: datetime | None = None,
    days: int = 7,
    limit: int = 5,
) -> list[str]:
    """The next available appointment starts, as ISO-8601 strings with offset."""
    settings = get_settings(session, workspace_id)
    tz = ZoneInfo(settings["timezone"])
    now_local = (now or datetime.now(dt_timezone.utc)).astimezone(tz)
    earliest = now_local + timedelta(minutes=int(settings["lead_time_minutes"]))
    holidays = set(settings.get("holidays") or [])
    duration = timedelta(minutes=int(settings["slot_minutes"]))
    buffer_ = timedelta(minutes=int(settings["buffer_minutes"]))
    step = duration + buffer_

    first_day = now_local.date()
    window_start = datetime.combine(first_day, time(0, 0), tzinfo=tz)
    window_end = window_start + timedelta(days=days + 1)
    busy = _busy_ranges(session, workspace_id, window_start, window_end)

    slots: list[str] = []
    for offset in range(days + 1):
        day: date = first_day + timedelta(days=offset)
        if day.isoformat() in holidays:
            continue
        weekday = WEEKDAY_KEYS[day.weekday()]
        for window in settings["working_hours"].get(weekday) or []:
            cursor = datetime.combine(day, _parse_hhmm(window[0]), tzinfo=tz)
            day_end = datetime.combine(day, _parse_hhmm(window[1]), tzinfo=tz)
            while cursor + duration <= day_end:
                slot_start, slot_end = cursor, cursor + duration
                if slot_start >= earliest and not any(
                    b_start < slot_end and b_end > slot_start for b_start, b_end in busy
                ):
                    slots.append(slot_start.isoformat())
                    if len(slots) >= limit:
                        return slots
                cursor += step
    return slots


def slot_is_bookable(session: Session, workspace_id: str, starts_at: datetime,
                     now: datetime | None = None) -> bool:
    """True only if the instant is on the workspace's grid and free."""
    settings = get_settings(session, workspace_id)
    tz = ZoneInfo(settings["timezone"])
    local = starts_at.astimezone(tz)
    now_local = (now or datetime.now(dt_timezone.utc)).astimezone(tz)
    if local < now_local + timedelta(minutes=int(settings["lead_time_minutes"])):
        return False
    if local.date().isoformat() in set(settings.get("holidays") or []):
        return False

    weekday = WEEKDAY_KEYS[local.weekday()]
    windows = settings["working_hours"].get(weekday) or []
    duration = timedelta(minutes=int(settings["slot_minutes"]))
    end = local + duration

    inside = False
    for window in windows:
        start_t = _parse_hhmm(window[0])
        end_t = _parse_hhmm(window[1])
        day_start = datetime.combine(local.date(), start_t, tzinfo=tz)
        day_end = datetime.combine(local.date(), end_t, tzinfo=tz)
        if day_start <= local and end <= day_end:
            # must sit on the slot grid
            minutes_from_start = (local - day_start).total_seconds() / 60
            if minutes_from_start % int(settings["slot_minutes"]) == 0:
                inside = True
                break
    if not inside:
        return False

    busy = _busy_ranges(session, workspace_id, local, end)
    return not any(b_start < end and b_end > local for b_start, b_end in busy)


# ---------------------------------------------------------------------------
# Booking operations
# ---------------------------------------------------------------------------


def _appointment_row(session: Session, appointment_id: str) -> dict | None:
    row = session.execute(
        text("select * from public.appointments where id = :id"), {"id": str(appointment_id)}
    ).mappings().first()
    return dict(row) if row else None


def get_appointment(session: Session, appointment_id: str) -> dict | None:
    return _appointment_row(session, appointment_id)


def list_appointments(session: Session, workspace_id: str, status: str | None = None,
                      limit: int = 100) -> list[dict]:
    if status:
        rows = session.execute(
            text("select * from public.appointments where workspace_id = :ws and status = :s "
                 "order by starts_at limit :limit"),
            {"ws": str(workspace_id), "s": status, "limit": limit},
        ).mappings().all()
    else:
        rows = session.execute(
            text("select * from public.appointments where workspace_id = :ws "
                 "order by starts_at limit :limit"),
            {"ws": str(workspace_id), "limit": limit},
        ).mappings().all()
    return [dict(r) for r in rows]


def _parse_iso(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BookingError(f"invalid datetime {value!r}") from exc
    if parsed.tzinfo is None:
        raise BookingError("a timezone-aware datetime is required")
    return parsed


def book_appointment(
    session: Session,
    *,
    organization_id: str,
    workspace_id: str,
    starts_at: str | datetime,
    lead_id: str | None = None,
    conversation_id: str | None = None,
    contact_name: str | None = None,
    contact_phone: str | None = None,
    contact_email: str | None = None,
    notes: str | None = None,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Book one slot. Raises BookingConflict when the slot is taken or invalid."""
    settings = get_settings(session, workspace_id)
    start = _parse_iso(starts_at) if isinstance(starts_at, str) else starts_at
    if start.tzinfo is None:
        raise BookingError("a timezone-aware datetime is required")
    end = start + timedelta(minutes=int(settings["slot_minutes"]))

    if idempotency_key:
        existing = session.execute(
            text("select * from public.appointments where workspace_id = :ws and idempotency_key = :k"),
            {"ws": str(workspace_id), "k": idempotency_key},
        ).mappings().first()
        if existing:
            return dict(existing)  # duplicate request → same appointment

    if not slot_is_bookable(session, workspace_id, start, now=now):
        raise BookingConflict("that time is not available")

    try:
        with session.begin_nested():
            row = session.execute(
                text(
                    "insert into public.appointments "
                    "(organization_id, workspace_id, lead_id, conversation_id, contact_name, contact_phone, "
                    " contact_email, starts_at, ends_at, timezone, notes, idempotency_key) "
                    "values (:org, :ws, :lead, :conv, :name, :phone, :email, :start, :end, :tz, :notes, :key) "
                    "returning *"
                ),
                {
                    "org": str(organization_id), "ws": str(workspace_id),
                    "lead": str(lead_id) if lead_id else None,
                    "conv": str(conversation_id) if conversation_id else None,
                    "name": contact_name, "phone": contact_phone, "email": contact_email,
                    "start": start, "end": end, "tz": settings["timezone"],
                    "notes": notes, "key": idempotency_key,
                },
            ).mappings().one()
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate in ("23P01", "23505"):
            raise BookingConflict("that time was just booked by someone else") from exc
        raise
    return dict(row)


def reschedule_appointment(
    session: Session,
    appointment_id: str,
    new_start: str | datetime,
    *,
    now: datetime | None = None,
) -> dict:
    current = _appointment_row(session, appointment_id)
    if current is None:
        raise BookingNotFound("appointment not found")
    if current["status"] in ("cancelled", "completed", "no_show"):
        raise BookingConflict(f"cannot reschedule a {current['status']} appointment")

    settings = get_settings(session, current["workspace_id"])
    start = _parse_iso(new_start) if isinstance(new_start, str) else new_start
    end = start + timedelta(minutes=int(settings["slot_minutes"]))

    if not slot_is_bookable(session, current["workspace_id"], start, now=now):
        raise BookingConflict("that time is not available")

    try:
        with session.begin_nested():
            row = session.execute(
                text("update public.appointments set starts_at = :start, ends_at = :end, "
                     "updated_at = now() where id = :id returning *"),
                {"start": start, "end": end, "id": str(appointment_id)},
            ).mappings().one()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) in ("23P01", "23505"):
            raise BookingConflict("that time was just booked by someone else") from exc
        raise
    return dict(row)


def cancel_appointment(session: Session, appointment_id: str, reason: str | None = None) -> dict:
    row = session.execute(
        text("update public.appointments set status = 'cancelled', notes = coalesce(:reason, notes), "
             "updated_at = now() where id = :id returning *"),
        {"reason": reason, "id": str(appointment_id)},
    ).mappings().first()
    if row is None:
        raise BookingNotFound("appointment not found")
    return dict(row)
