from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import set_tenant_context
from ..deps import CurrentUser, get_current_user, get_session
from ..schemas import LoginIn, MeOut, MembershipOut, SignupIn, TokenOut, UserOut
from ..security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/signup", response_model=TokenOut, status_code=201)
def signup(payload: SignupIn, session: Session = Depends(get_session)) -> TokenOut:
    email = payload.email.strip().lower()
    existing = session.execute(
        text("select id from app.find_user_by_email(:email)"), {"email": email}
    ).first()
    if existing is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    # The id is generated here rather than with INSERT ... RETURNING: returning
    # the new row would need the SELECT policy, and no session exists yet.
    user_id = uuid4()
    session.execute(
        text(
            "insert into public.users (id, email, password_hash, full_name) "
            "values (:id, :email, :password_hash, :full_name)"
        ),
        {
            "id": str(user_id),
            "email": email,
            "password_hash": hash_password(payload.password),
            "full_name": payload.full_name,
        },
    )
    set_tenant_context(session, user_id=str(user_id))

    return TokenOut(
        access_token=create_access_token(str(user_id)),
        user=UserOut(id=user_id, email=email, full_name=payload.full_name),
    )


@router.post("/login", response_model=TokenOut)
def login(payload: LoginIn, session: Session = Depends(get_session)) -> TokenOut:
    email = payload.email.strip().lower()
    row = session.execute(
        text("select id, email, password_hash, full_name, is_active from app.find_user_by_email(:email)"),
        {"email": email},
    ).mappings().first()

    if row is None or not row["is_active"] or not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    set_tenant_context(session, user_id=str(row["id"]))
    return TokenOut(
        access_token=create_access_token(str(row["id"])),
        user=UserOut(id=row["id"], email=row["email"], full_name=row["full_name"]),
    )


@router.get("/me", response_model=MeOut)
def me(user: CurrentUser = Depends(get_current_user), session: Session = Depends(get_session)) -> MeOut:
    rows = session.execute(
        text(
            "select o.id as organization_id, o.name as organization_name, o.slug as organization_slug, m.role "
            "from public.organizations o "
            "join public.organization_members m on m.organization_id = o.id and m.user_id = :uid "
            "order by o.created_at"
        ),
        {"uid": str(user.id)},
    ).mappings().all()
    return MeOut(
        user=UserOut(id=user.id, email=user.email, full_name=user.full_name),
        memberships=[MembershipOut(**dict(r)) for r in rows],
    )
