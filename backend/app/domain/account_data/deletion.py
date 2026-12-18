"""Account deletion (NFR-9: primary data purged within 24 hours).

`request_deletion` runs in the request: it re-checks the password, marks the user `pending_deletion` (sign-in and
every token stop working at once), revokes every session, asks running jobs to stop and queues `account.purge`.

The purge job deletes stored objects first and database rows second, so a retry after a storage failure finds the
same keys again. Deleting the workspace cascades to every workspace table; deleting the user cascades to the profile,
roles, memberships, sessions and email tokens. Audit records are kept as the security trail, but their IP address
and user agent are erased.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import set_system_context
from app.core.errors import ValidationFailed
from app.core.security import verify_password
from app.domain.audit import service as audit
from app.domain.audit.service import ClientInfo
from app.domain.jobs.service import create_job
from app.domain.storage import get_storage
from app.models import (
    AuditLog,
    AuthenticationSession,
    BackgroundJob,
    DataExport,
    Resource,
    ResourceFile,
    ResourceUrl,
    UploadedDocument,
    User,
    Workspace,
)
from app.models.infrastructure import TERMINAL_JOB_STATUSES
from app.models.research import ResearchSource
from app.workers.registry import JobContext, RetryableJobError, job_handler

ACCOUNT_PURGE = "account.purge"


async def request_deletion(
    db: AsyncSession, *, user_id: uuid.UUID, password: str, client: ClientInfo | None
) -> tuple[uuid.UUID, str]:
    """Mark the account for deletion and queue the purge. `db` is a system-context session."""
    user = await db.get(User, user_id)
    if user is None or user.status != "active" or not verify_password(user.password_hash, password):
        raise ValidationFailed("Your password is incorrect.", code="invalid_password")
    now = datetime.now(UTC)
    workspace_ids = list(await db.scalars(select(Workspace.id).where(Workspace.owner_user_id == user_id)))

    user.status = "pending_deletion"
    await db.execute(
        update(AuthenticationSession)
        .where(AuthenticationSession.user_id == user_id, AuthenticationSession.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason="account_deleted")
    )
    if workspace_ids:
        await db.execute(
            update(BackgroundJob)
            .where(
                BackgroundJob.workspace_id.in_(workspace_ids),
                BackgroundJob.status.not_in(TERMINAL_JOB_STATUSES),
            )
            .values(cancel_requested=True)
        )
    # The purge job belongs to no workspace, so deleting the workspace does not delete the job that does it.
    job = await create_job(
        db,
        job_type=ACCOUNT_PURGE,
        queue="maintenance",
        workspace_id=None,
        created_by=None,
        payload={"user_id": str(user_id)},
        max_attempts=5,
        idempotency_key=f"{ACCOUNT_PURGE}:{user_id}",
    )
    await audit.record(
        db,
        "account.deletion_requested",
        actor_user_id=user_id,
        workspace_id=workspace_ids[0] if workspace_ids else None,
        client=client,
        metadata={"workspaces": len(workspace_ids)},
    )
    return job.id, job.queue


async def storage_keys(session: AsyncSession, workspace_ids: list[uuid.UUID]) -> list[str]:
    """Every object-storage key that belongs to these workspaces."""
    if not workspace_ids:
        return []
    queries = [
        select(ResourceFile.storage_key).where(ResourceFile.workspace_id.in_(workspace_ids)),
        select(Resource.extracted_text_key).where(Resource.workspace_id.in_(workspace_ids)),
        select(ResourceUrl.snapshot_key).where(ResourceUrl.workspace_id.in_(workspace_ids)),
        select(UploadedDocument.storage_key).where(UploadedDocument.workspace_id.in_(workspace_ids)),
        select(ResearchSource.snapshot_key).where(ResearchSource.workspace_id.in_(workspace_ids)),
        select(ResearchSource.text_key).where(ResearchSource.workspace_id.in_(workspace_ids)),
        select(DataExport.storage_key).where(DataExport.workspace_id.in_(workspace_ids)),
    ]
    keys: set[str] = set()
    for q in queries:
        keys.update(k for k in await session.scalars(q) if k)
    return sorted(keys)


@job_handler(ACCOUNT_PURGE, queue="maintenance", timeout_seconds=1800)
async def purge_account(ctx: JobContext) -> dict[str, Any]:
    user_id = uuid.UUID(str(ctx.payload["user_id"]))
    async with ctx.sessionmaker() as session:
        await set_system_context(session)
        user = await session.get(User, user_id)
        if user is None:
            return {"already_purged": True}
        if user.status != "pending_deletion":
            return {"skipped": "not_pending_deletion"}
        workspace_ids = list(await session.scalars(select(Workspace.id).where(Workspace.owner_user_id == user_id)))
        keys = await storage_keys(session, workspace_ids)

    await ctx.progress(10, "objects", "Deleting stored files")
    storage = get_storage()
    try:
        for i, key in enumerate(keys):
            await storage.delete(key)
            if i % 50 == 49:
                await ctx.report(10 + int(60 * i / len(keys)), "objects", None)
    except Exception as exc:
        raise RetryableJobError("storage_unavailable", "Stored files could not be deleted yet.") from exc

    await ctx.report(75, "records", "Deleting records")
    async with ctx.sessionmaker() as session, session.begin():
        await set_system_context(session)
        scope = AuditLog.actor_user_id == user_id
        if workspace_ids:
            scope = or_(scope, AuditLog.workspace_id.in_(workspace_ids))
        # The audit trigger allows this one update (both columns to NULL) only when app.audit_redact is on.
        await session.execute(text("SELECT set_config('app.audit_redact', 'on', true)"))
        await session.execute(update(AuditLog).where(scope).values(ip=None, user_agent=None))
        await session.execute(text("SELECT set_config('app.audit_redact', 'off', true)"))
        # Core deletes: the database cascades (ON DELETE CASCADE) remove every dependent row.
        if workspace_ids:
            await session.execute(delete(Workspace).where(Workspace.id.in_(workspace_ids)))
        await session.execute(delete(User).where(User.id == user_id))
        await audit.record(
            session,
            "account.deleted",
            actor_user_id=user_id,
            workspace_id=None,
            metadata={"workspaces": len(workspace_ids), "objects": len(keys)},
        )
    return {"workspaces_deleted": len(workspace_ids), "objects_deleted": len(keys)}
