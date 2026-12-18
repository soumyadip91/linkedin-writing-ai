from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import SystemDb, WorkspaceDb, account_service, client_info, current_user, require_verified_email
from app.api.v1.auth import _clear_session_cookies
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, TooManyRequests, ValidationFailed
from app.core.rate_limit import Limit, hit
from app.domain.account_data import deletion
from app.domain.account_data.export import ACCOUNT_EXPORT
from app.domain.account_data.usage import UsageSummary, usage_summary
from app.domain.accounts.service import AccountService, CurrentUser
from app.domain.audit import service as audit
from app.domain.jobs.service import create_job, dispatch
from app.domain.storage import get_storage
from app.models import DataExport, UserProfile
from app.models.mastery import WritingMode
from app.schemas.auth import ChangePasswordRequest, MessageResponse, ProfileOut, ProfileUpdate, SessionOut

DELETE_ATTEMPTS = Limit("account_delete", 5, 900, fail_closed=True)

router = APIRouter(prefix="/account", tags=["account"])


@router.get("/profile", response_model=ProfileOut)
async def get_profile(db: SystemDb, user: CurrentUser = Depends(current_user)) -> ProfileOut:
    p = await db.get(UserProfile, user.user_id)
    if p is None:
        raise NotFound("Profile not found.")
    return ProfileOut.model_validate(p, from_attributes=True)


@router.put("/profile", response_model=ProfileOut)
async def update_profile(body: ProfileUpdate, db: SystemDb, user: CurrentUser = Depends(current_user)) -> ProfileOut:
    p = await db.get(UserProfile, user.user_id)
    if p is None:
        raise NotFound("Profile not found.")
    changes = body.model_dump(exclude_unset=True)
    if "default_mode" in changes:
        slug = (changes["default_mode"] or "").strip() or None
        if slug is not None:
            exists = await db.scalar(
                select(WritingMode.id).where(WritingMode.slug == slug, WritingMode.active.is_(True))
            )
            if exists is None:
                raise ValidationFailed("That writing mode does not exist.", code="invalid_mode")
        changes["default_mode"] = slug
    if "default_audience" in changes:
        changes["default_audience"] = (changes["default_audience"] or "").strip() or None
    for field, value in changes.items():
        if field == "display_name" and value is None:
            continue
        setattr(p, field, value)
    if "ai_training_opt_in" in changes:
        await audit.record(
            db,
            "account.ai_training_preference_changed",
            actor_user_id=user.user_id,
            workspace_id=user.workspace_id,
            metadata={"opt_in": bool(changes["ai_training_opt_in"])},
        )
    await db.flush()
    return ProfileOut.model_validate(p, from_attributes=True)


@router.put("/password", response_model=MessageResponse)
async def change_password(
    body: ChangePasswordRequest,
    user: CurrentUser = Depends(current_user),
    svc: AccountService = Depends(account_service),
) -> MessageResponse:
    await svc.change_password(user, body.current_password, body.new_password)
    return MessageResponse(message="Password changed. Other sessions were signed out.")


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    user: CurrentUser = Depends(current_user), svc: AccountService = Depends(account_service)
) -> list[SessionOut]:
    rows = await svc.list_sessions(user.user_id)
    return [
        SessionOut(
            id=r.id,
            created_at=r.created_at,
            last_used_at=r.last_used_at,
            expires_at=r.expires_at,
            ip=str(r.ip) if r.ip else None,
            user_agent=r.user_agent,
            current=r.id == user.session_id,
        )
        for r in rows
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    user: CurrentUser = Depends(current_user),
    svc: AccountService = Depends(account_service),
) -> Response:
    if not await svc.revoke_session(user.user_id, session_id):
        raise NotFound("Session not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------------------------------------- usage


class MeterOut(BaseModel):
    used: int
    limit: int


class AccountUsageOut(BaseModel):
    period_start: datetime
    period_end: datetime
    generations: MeterOut
    active_generations: MeterOut
    research_runs: MeterOut
    active_research_runs: MeterOut
    resources: MeterOut
    storage_bytes: MeterOut
    ai_calls: int
    ai_input_tokens: int
    ai_output_tokens: int
    ai_cost_usd: float
    search_cost_usd: float


def usage_out(u: UsageSummary) -> AccountUsageOut:
    data = u.as_dict()
    data["ai_cost_usd"] = float(u.ai_cost_usd)
    data["search_cost_usd"] = float(u.search_cost_usd)
    return AccountUsageOut.model_validate(data)


@router.get("/usage", response_model=AccountUsageOut)
async def get_usage(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> AccountUsageOut:
    """Usage this calendar month (UTC) against the workspace's limits, and AI spend from the metering ledger."""
    return usage_out(await usage_summary(db, user.workspace_id))


# ----------------------------------------------------------------------------------------------- exports


class ExportOut(BaseModel):
    id: uuid.UUID
    status: Literal["queued", "running", "ready", "failed", "expired"]
    created_at: datetime
    completed_at: datetime | None
    expires_at: datetime | None
    size_bytes: int | None
    error_message: str | None
    job_id: uuid.UUID | None


def _export_out(e: DataExport) -> ExportOut:
    return ExportOut(
        id=e.id,
        status=e.status,
        created_at=e.created_at,
        completed_at=e.completed_at,
        expires_at=e.expires_at,
        size_bytes=e.size_bytes,
        error_message=e.error_message,
        job_id=e.background_job_id,
    )


async def _dispatch_after_commit(jobs: list[tuple[uuid.UUID, str]]) -> None:
    await dispatch(jobs)


@router.post("/exports", response_model=ExportOut, status_code=status.HTTP_202_ACCEPTED)
async def request_export(
    request: Request,
    db: WorkspaceDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_verified_email),
) -> ExportOut:
    """Queue a full export of the account's data (ZIP). Only the person who asked can download it."""
    s = get_settings()
    active = await db.scalar(
        select(DataExport.id).where(DataExport.created_by == user.user_id, DataExport.status.in_(("queued", "running")))
    )
    if active is not None:
        raise Conflict("An export is already being prepared.", code="export_in_progress")
    since = datetime.now(UTC) - timedelta(days=1)
    recent = await db.scalar(
        select(func.count())
        .select_from(DataExport)
        .where(DataExport.created_by == user.user_id, DataExport.created_at >= since)
    )
    if (recent or 0) >= s.export_max_per_day:
        raise TooManyRequests(3600, f"You can request {s.export_max_per_day} exports a day. Try again later.")
    export = DataExport(workspace_id=user.workspace_id, created_by=user.user_id, status="queued")
    db.add(export)
    await db.flush()
    job = await create_job(
        db,
        job_type=ACCOUNT_EXPORT,
        queue="maintenance",
        workspace_id=user.workspace_id,
        created_by=user.user_id,
        payload={"export_id": str(export.id)},
        max_attempts=1,
    )
    export.background_job_id = job.id
    await audit.record(
        db,
        "account.export_requested",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="data_export",
        target_id=str(export.id),
    )
    await db.flush()
    await db.refresh(export)
    background.add_task(_dispatch_after_commit, [(job.id, job.queue)])
    return _export_out(export)


@router.get("/exports", response_model=list[ExportOut])
async def list_exports(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[ExportOut]:
    rows = await db.scalars(
        select(DataExport).where(DataExport.created_by == user.user_id).order_by(DataExport.created_at.desc()).limit(20)
    )
    return [_export_out(e) for e in rows]


@router.get("/exports/{export_id}/download", response_model=None)
async def download_export(
    export_id: uuid.UUID, request: Request, db: WorkspaceDb, user: CurrentUser = Depends(current_user)
) -> Response:
    export = await db.get(DataExport, export_id)
    # Row-Level Security limits the lookup to the workspace; the export also belongs to the person who asked.
    if export is None or export.created_by != user.user_id:
        raise NotFound("Export not found.")
    now = datetime.now(UTC)
    if export.status != "ready" or export.storage_key is None or (export.expires_at and export.expires_at <= now):
        raise Conflict("This export is not available to download.", code="export_unavailable")
    await audit.record(
        db,
        "account.export_downloaded",
        actor_user_id=user.user_id,
        workspace_id=user.workspace_id,
        client=client_info(request),
        target_type="data_export",
        target_id=str(export.id),
    )
    filename = f"writing-ai-export-{export.created_at:%Y%m%d}.zip"
    storage = get_storage()
    url = await storage.download_url(export.storage_key, filename, "application/zip")
    if url is not None:
        return RedirectResponse(url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    return Response(
        content=await storage.get(export.storage_key),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


# ---------------------------------------------------------------------------------------------- deletion


class DeleteAccountIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    confirm: Literal["DELETE"]


@router.delete("", status_code=status.HTTP_202_ACCEPTED, response_model=MessageResponse)
async def delete_account(
    body: DeleteAccountIn,
    request: Request,
    response: Response,
    db: SystemDb,
    background: BackgroundTasks,
    user: CurrentUser = Depends(current_user),
) -> MessageResponse:
    """Delete the account and all of its data. Needs the password; sign-in stops working at once and the data is
    purged by a background job (normally within minutes, always within 24 hours)."""
    await hit(DELETE_ATTEMPTS, str(user.user_id))
    job = await deletion.request_deletion(db, user_id=user.user_id, password=body.password, client=client_info(request))
    _clear_session_cookies(response)
    background.add_task(_dispatch_after_commit, [job])
    return MessageResponse(message="Your account is being deleted. You have been signed out.")
