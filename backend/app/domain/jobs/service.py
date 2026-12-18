"""Durable background jobs.

PostgreSQL is the source of truth for job state; Celery only delivers work. A job row is created in
the same transaction as the domain change that needs it (transactional outbox). Dispatch happens
after commit; a periodic sweeper re-dispatches anything that was never delivered, so a crash
between commit and enqueue cannot lose a job.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.core.logging import get_logger
from app.core.redis import get_redis
from app.models import BackgroundJob
from app.models.infrastructure import TERMINAL_JOB_STATUSES

log = get_logger(__name__)

QUEUES = ("ingest", "fetch", "ai", "research", "maintenance")


def channel(job_id: uuid.UUID | str) -> str:
    return f"jobs:{job_id}"


def job_snapshot(job: BackgroundJob) -> dict[str, Any]:
    return {
        "job_id": str(job.id),
        "type": job.type,
        "status": job.status,
        "progress_pct": job.progress_pct,
        "current_step": job.current_step,
        "message": job.message,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "result": job.result if job.status == "succeeded" else None,
    }


async def create_job(
    session: AsyncSession,
    *,
    job_type: str,
    queue: str,
    workspace_id: uuid.UUID | None,
    created_by: uuid.UUID | None,
    payload: dict[str, Any] | None = None,
    max_attempts: int = 3,
    idempotency_key: str | None = None,
) -> BackgroundJob:
    if queue not in QUEUES:
        raise ValueError(f"Unknown queue {queue!r}")
    if idempotency_key:
        existing = await session.scalar(select(BackgroundJob).where(BackgroundJob.idempotency_key == idempotency_key))
        if existing is not None:
            return existing
    job = BackgroundJob(
        type=job_type,
        queue=queue,
        workspace_id=workspace_id,
        created_by=created_by,
        payload=payload or {},
        max_attempts=max_attempts,
        idempotency_key=idempotency_key,
        status="pending",
    )
    session.add(job)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError:
        if idempotency_key:
            existing = await session.scalar(
                select(BackgroundJob).where(BackgroundJob.idempotency_key == idempotency_key)
            )
            if existing is not None:
                return existing
        raise
    return job


async def get_job(session: AsyncSession, job_id: uuid.UUID) -> BackgroundJob:
    """Workspace-scoped lookup: RLS hides other workspaces' jobs, which then read as not found."""
    job = await session.get(BackgroundJob, job_id)
    if job is None:
        raise NotFound("Job not found.", code="job_not_found")
    return job


async def list_jobs(session: AsyncSession, workspace_id: uuid.UUID, limit: int = 25) -> list[BackgroundJob]:
    rows = await session.scalars(
        select(BackgroundJob)
        .where(BackgroundJob.workspace_id == workspace_id)
        .order_by(BackgroundJob.created_at.desc())
        .limit(limit)
    )
    return list(rows)


async def request_cancel(session: AsyncSession, job: BackgroundJob) -> BackgroundJob:
    if job.status in TERMINAL_JOB_STATUSES:
        return job
    job.cancel_requested = True
    if job.status == "pending":
        job.status = "cancelled"
        job.finished_at = datetime.now(UTC)
        job.message = "Cancelled before it started."
    await session.flush()
    await publish(job.id, {"event": "status", **job_snapshot(job)})
    return job


async def publish(job_id: uuid.UUID, payload: dict[str, Any]) -> None:
    """Best-effort progress fan-out. Clients also re-read job state, so a lost message is harmless."""
    try:
        redis = get_redis()
        seq = await redis.incr(f"{channel(job_id)}:seq")
        await redis.expire(f"{channel(job_id)}:seq", 86400)
        await redis.publish(channel(job_id), json.dumps({"seq": seq, **payload}, default=str))
    except Exception as exc:  # noqa: BLE001 - progress delivery must never break job execution
        log.warning("job_publish_failed", job_id=str(job_id), error_type=type(exc).__name__)


def send_to_broker(job_id: uuid.UUID, queue: str, countdown: int | None = None) -> bool:
    """Send one job to Celery. Safe to repeat: the runner ignores jobs that are not runnable."""
    from app.workers.celery_app import celery_app

    try:
        celery_app.send_task("app.workers.tasks.run_job", args=[str(job_id)], queue=queue, countdown=countdown)
        return True
    except Exception as exc:  # noqa: BLE001 - the sweeper retries undelivered jobs
        log.error("job_dispatch_failed", job_id=str(job_id), error_type=type(exc).__name__)
        return False


async def dispatch(jobs: list[tuple[uuid.UUID, str]]) -> None:
    """Deliver committed jobs and record the delivery time. Call only after the creating transaction commits."""
    from app.core.db import system_session

    delivered = [job_id for job_id, queue in jobs if send_to_broker(job_id, queue)]
    if delivered:
        async with system_session() as session:
            await session.execute(
                update(BackgroundJob)
                .where(BackgroundJob.id.in_(delivered), BackgroundJob.status == "pending")
                .values(enqueued_at=datetime.now(UTC))
            )
