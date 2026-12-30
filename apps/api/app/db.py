from __future__ import annotations

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings, normalize_database_url


class Base(DeclarativeBase):
    pass


engine = create_engine(
    normalize_database_url(get_settings().database_url),
    pool_pre_ping=True,
    future=True,
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def set_tenant_context(session: Session, *, user_id: str | None = None,
                       organization_id: str | None = None,
                       workspace_id: str | None = None) -> None:
    """Set transaction-local tenant context.

    set_config(..., is_local=true) is scoped to the current transaction, so a
    pooled connection never leaks one tenant's context to the next request.
    """
    if user_id is not None:
        session.execute(text("select set_config('app.current_user_id', :v, true)"), {"v": str(user_id)})
    if organization_id is not None:
        session.execute(text("select set_config('app.current_organization_id', :v, true)"),
                        {"v": str(organization_id)})
    if workspace_id is not None:
        session.execute(text("select set_config('app.current_workspace_id', :v, true)"),
                        {"v": str(workspace_id)})


def set_system_context(session: Session, *, workspace_id: str) -> None:
    """Transaction-scoped system context for an inbound webhook.

    Used only after the webhook signature is verified and the phone number has
    resolved to exactly one workspace. It lets that one workspace's rows be
    read and written for this transaction, and nothing else.
    """
    session.execute(text("select set_config('app.system_workspace_id', :v, true)"), {"v": str(workspace_id)})


def clear_tenant_context(session: Session) -> None:
    session.execute(text(
        "select set_config('app.current_user_id', '', true),"
        "       set_config('app.current_organization_id', '', true),"
        "       set_config('app.current_workspace_id', '', true)"
    ))
