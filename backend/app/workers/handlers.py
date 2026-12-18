"""Job handlers available in Phase 1. Later phases register ingestion, analysis and generation handlers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import CursorResult, delete

from app.core.db import set_system_context
from app.models import AuthenticationSession, EmailToken
from app.workers.registry import JobContext, job_handler

AUTH_PURGE = "maintenance.purge_expired_auth"


@job_handler(AUTH_PURGE, queue="maintenance", timeout_seconds=300)
async def purge_expired_auth(ctx: JobContext) -> dict[str, Any]:
    """Delete long-expired sessions and used/expired email tokens (data minimisation)."""
    now = datetime.now(UTC)
    await ctx.progress(10, "sessions", "Removing expired sessions")
    async with ctx.sessionmaker() as session, session.begin():
        await set_system_context(session)
        sessions = await session.execute(
            delete(AuthenticationSession).where(
                (AuthenticationSession.absolute_expires_at < now - timedelta(days=7))
                | (AuthenticationSession.revoked_at < now - timedelta(days=30))
            )
        )
        await ctx.progress(60, "email_tokens", "Removing expired email tokens")
        tokens = await session.execute(delete(EmailToken).where(EmailToken.expires_at < now - timedelta(days=7)))
    return {
        "sessions_deleted": _rowcount(sessions),
        "email_tokens_deleted": _rowcount(tokens),
    }


def _rowcount(result: object) -> int:
    return result.rowcount or 0 if isinstance(result, CursorResult) else 0
