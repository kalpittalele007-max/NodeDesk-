from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def write_audit(
    session: Session,
    *,
    organization_id: str,
    action: str,
    entity_type: str,
    workspace_id: str | None = None,
    actor_user_id: str | None = None,
    entity_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append one audit row inside the caller's transaction.

    audit_logs has INSERT + SELECT policies only, so nothing the runtime role
    does can rewrite or delete history.
    """
    session.execute(
        text(
            "insert into public.audit_logs "
            "(organization_id, workspace_id, actor_user_id, action, entity_type, entity_id, metadata) "
            "values (:org, :ws, :actor, :action, :entity_type, :entity_id, cast(:meta as jsonb))"
        ),
        {
            "org": str(organization_id),
            "ws": str(workspace_id) if workspace_id else None,
            "actor": str(actor_user_id) if actor_user_id else None,
            "action": action,
            "entity_type": entity_type,
            "entity_id": str(entity_id) if entity_id else None,
            "meta": json.dumps(metadata or {}),
        },
    )


def new_request_id() -> str:
    return str(uuid.uuid4())
