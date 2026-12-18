"""Append-only audit trail for security-relevant events. Never store content or secrets here."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.request_context import get_request_id
from app.models import AuditLog


@dataclass(frozen=True)
class ClientInfo:
    ip: str | None
    user_agent: str | None


async def record(
    session: AsyncSession,
    action: str,
    *,
    actor_user_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    client: ClientInfo | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            action=action,
            actor_user_id=actor_user_id,
            workspace_id=workspace_id,
            target_type=target_type,
            target_id=target_id,
            ip=client.ip if client else None,
            user_agent=(client.user_agent or "")[:400] if client else None,
            request_id=get_request_id(),
            event_metadata=metadata or {},
        )
    )
