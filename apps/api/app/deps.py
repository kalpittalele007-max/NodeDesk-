from __future__ import annotations

import hmac
from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.orm import Session

from .config import get_settings
from .db import SessionLocal, set_system_context, set_tenant_context
from .security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


def get_session():
    """One session (and one transaction) per request."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@dataclass
class CurrentUser:
    id: UUID
    email: str
    full_name: str


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: Session = Depends(get_session),
) -> CurrentUser:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = decode_access_token(credentials.credentials)
        user_id = UUID(payload["sub"])
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    # Transaction-scoped identity: every RLS policy below reads this.
    set_tenant_context(session, user_id=str(user_id))

    row = session.execute(
        text("select id, email, full_name from public.users where id = :id"),
        {"id": str(user_id)},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=401, detail="Account not found")
    return CurrentUser(id=row["id"], email=row["email"], full_name=row["full_name"])


def get_workspace(
    workspace_id: UUID,
    user: CurrentUser = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> dict:
    """Resolve a workspace the caller is allowed to see.

    If RLS hides the row, the workspace is reported as not found: the caller
    must not learn whether another tenant's workspace id exists.
    """
    set_tenant_context(session, workspace_id=str(workspace_id))
    row = session.execute(
        text("select * from public.workspaces where id = :id"),
        {"id": str(workspace_id)},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    return dict(row)


# ---------------------------------------------------------------------------
# Service-token access for the voice worker
# ---------------------------------------------------------------------------


def require_service_token(x_service_token: str = Header(default="", alias="X-Service-Token")) -> None:
    """The LiveKit worker authenticates with a shared service token, not a user."""
    expected = get_settings().voice_service_token
    if not expected or not x_service_token or not hmac.compare_digest(x_service_token, expected):
        raise HTTPException(status_code=401, detail="Invalid service token")


def get_service_workspace(
    workspace_id: UUID,
    _: None = Depends(require_service_token),
    session: Session = Depends(get_session),
) -> dict:
    """Resolve the workspace for a service call and set the system context to it."""
    org_id = session.execute(
        text("select app.workspace_organization(:w)"), {"w": str(workspace_id)}
    ).scalar()
    if org_id is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    set_system_context(session, workspace_id=str(workspace_id))
    return {"id": str(workspace_id), "organization_id": str(org_id)}
