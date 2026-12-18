from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.deps import WorkspaceDb, current_user
from app.core.db import workspace_session
from app.core.logging import get_logger
from app.core.redis import get_redis
from app.domain.accounts.service import CurrentUser
from app.domain.jobs import service as jobs
from app.models.infrastructure import TERMINAL_JOB_STATUSES, BackgroundJob

router = APIRouter(prefix="/jobs", tags=["jobs"])
log = get_logger(__name__)

KEEPALIVE_SECONDS = 15
MAX_STREAM_SECONDS = 30 * 60


class JobOut(BaseModel):
    id: uuid.UUID
    type: str
    status: str
    progress_pct: int
    current_step: str | None
    message: str | None
    error_code: str | None
    error_message: str | None
    result: dict[str, object] | None
    attempts: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def _out(job: BackgroundJob) -> JobOut:
    return JobOut(
        id=job.id,
        type=job.type,
        status=job.status,
        progress_pct=job.progress_pct,
        current_step=job.current_step,
        message=job.message,
        error_code=job.error_code,
        error_message=job.error_message,
        result=job.result if job.status == "succeeded" else None,
        attempts=job.attempts,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


@router.get("", response_model=list[JobOut])
async def list_jobs(db: WorkspaceDb, user: CurrentUser = Depends(current_user)) -> list[JobOut]:
    return [_out(j) for j in await jobs.list_jobs(db, user.workspace_id)]


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: uuid.UUID, db: WorkspaceDb) -> JobOut:
    return _out(await jobs.get_job(db, job_id))


@router.post("/{job_id}/cancel", response_model=JobOut)
async def cancel_job(job_id: uuid.UUID, db: WorkspaceDb) -> JobOut:
    job = await jobs.get_job(db, job_id)
    return _out(await jobs.request_cancel(db, job))


def _sse(event: str, data: dict[str, object], event_id: int | None = None) -> str:
    lines = [f"event: {event}"]
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"data: {json.dumps(data, default=str)}")
    return "\n".join(lines) + "\n\n"


@router.get("/{job_id}/events")
async def job_events(
    job_id: uuid.UUID, request: Request, user: CurrentUser = Depends(current_user)
) -> StreamingResponse:
    """Server-Sent Events: a status snapshot first, then progress events until the job ends."""

    async def read_snapshot() -> dict[str, object]:
        async with workspace_session(user.workspace_id) as db:
            return jobs.job_snapshot(await jobs.get_job(db, job_id))  # 404 outside the caller's workspace

    await read_snapshot()  # authorise before the stream starts

    async def stream() -> AsyncIterator[str]:
        # Subscribe before reading the snapshot so no event published in between can be missed.
        pubsub = get_redis().pubsub()
        await pubsub.subscribe(jobs.channel(job_id))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + MAX_STREAM_SECONDS
        try:
            snapshot = await read_snapshot()
            yield _sse("status", snapshot)
            if snapshot["status"] in TERMINAL_JOB_STATUSES:
                return
            while loop.time() < deadline:
                if await request.is_disconnected():
                    return
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=KEEPALIVE_SECONDS)
                if message is None:
                    # Re-read state in case a published message was missed; also acts as keepalive.
                    current = await read_snapshot()
                    if current["status"] in TERMINAL_JOB_STATUSES:
                        yield _sse("status", current)
                        return
                    yield ": keepalive\n\n"
                    continue
                data = json.loads(message["data"])
                event = data.pop("event", "progress")
                seq = data.pop("seq", None)
                yield _sse(event, data, seq)
                if event == "status" and data.get("status") in TERMINAL_JOB_STATUSES:
                    return
        finally:
            await pubsub.unsubscribe(jobs.channel(job_id))
            await pubsub.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
