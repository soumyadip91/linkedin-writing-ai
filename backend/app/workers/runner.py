"""Job execution with durable state transitions, heartbeats, retries and dead-lettering."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.db import set_system_context
from app.core.logging import get_logger
from app.domain.jobs.service import job_snapshot, publish, send_to_broker
from app.models import BackgroundJob
from app.workers.registry import JobCancelled, JobContext, JobError, RetryableJobError, get_handler

log = get_logger(__name__)

HEARTBEAT_SECONDS = 30
RUNNABLE = ("pending", "retrying")


def _now() -> datetime:
    return datetime.now(UTC)


def backoff_seconds(attempt: int) -> int:
    return int(min(30 * (2 ** max(attempt - 1, 0)), 1800))


class _Sys:
    """Short system transactions (each commits on exit)."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self.maker = maker

    @contextlib.asynccontextmanager
    async def tx(self) -> Any:
        async with self.maker() as session, session.begin():
            await set_system_context(session)
            yield session


async def execute_job(job_id: uuid.UUID, maker: async_sessionmaker[AsyncSession]) -> str:
    """Run one job. Returns the final status observed. Never raises for job-level failures."""
    sys = _Sys(maker)

    # 1. Claim the job atomically.
    async with sys.tx() as session:
        job = await session.scalar(
            select(BackgroundJob).where(BackgroundJob.id == job_id).with_for_update(skip_locked=True)
        )
        if job is None:
            return "missing_or_locked"
        if job.status not in RUNNABLE:
            return str(job.status)
        if job.cancel_requested:
            job.status, job.finished_at, job.message = "cancelled", _now(), "Cancelled."
            await publish(job.id, {"event": "status", **job_snapshot(job)})
            return "cancelled"
        spec = get_handler(job.type)
        if spec is None:
            job.status, job.finished_at = "failed", _now()
            job.error_code, job.error_message = "unknown_job_type", "This job type is not supported."
            await publish(job.id, {"event": "status", **job_snapshot(job)})
            return "failed"
        job.status = "running"
        job.attempts += 1
        job.started_at = job.started_at or _now()
        job.heartbeat_at = _now()
        job.error_code = job.error_message = None
        ctx_data = (job.type, job.workspace_id, job.created_by, dict(job.payload), job.attempts, job.max_attempts)
        await publish(job.id, {"event": "status", **job_snapshot(job)})

    job_type, workspace_id, user_id, payload, attempt, max_attempts = ctx_data

    async def report(pct: int, step: str | None, message: str | None) -> None:
        async with sys.tx() as s:
            await s.execute(
                update(BackgroundJob)
                .where(BackgroundJob.id == job_id)
                .values(progress_pct=pct, current_step=step, message=message, heartbeat_at=_now())
            )
        await publish(job_id, {"event": "progress", "progress_pct": pct, "current_step": step, "message": message})

    async def is_cancel_requested() -> bool:
        async with sys.tx() as s:
            return bool(await s.scalar(select(BackgroundJob.cancel_requested).where(BackgroundJob.id == job_id)))

    async def heartbeat() -> None:
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            async with sys.tx() as s:
                await s.execute(update(BackgroundJob).where(BackgroundJob.id == job_id).values(heartbeat_at=_now()))

    ctx = JobContext(
        job_id=job_id,
        job_type=job_type,
        workspace_id=workspace_id,
        user_id=user_id,
        payload=payload,
        attempt=attempt,
        sessionmaker=maker,
        report=report,
        is_cancel_requested=is_cancel_requested,
    )
    beat = asyncio.create_task(heartbeat())
    outcome: dict[str, Any]
    try:
        result = await asyncio.wait_for(spec.handler(ctx), timeout=spec.timeout_seconds)
        outcome = {"status": "succeeded", "result": result or {}}
    except JobCancelled:
        outcome = {"status": "cancelled"}
    except RetryableJobError as exc:
        outcome = {"status": "retryable", "code": exc.code, "message": exc.message}
    except TimeoutError:
        outcome = {"status": "retryable", "code": "timeout", "message": "The job took too long and was stopped."}
    except JobError as exc:
        outcome = {"status": "failed", "code": exc.code, "message": exc.message}
    except Exception:
        ref = uuid.uuid4().hex
        log.exception("job_unhandled_error", job_id=str(job_id), job_type=job_type, error_ref=ref)
        outcome = {"status": "failed", "code": "internal_error", "message": "Something went wrong.", "ref": ref}
    finally:
        beat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beat

    return await _finish(sys, job_id, outcome, attempt, max_attempts)


async def _finish(sys: _Sys, job_id: uuid.UUID, outcome: dict[str, Any], attempt: int, max_attempts: int) -> str:
    now = _now()
    retry_in: int | None = None
    async with sys.tx() as session:
        job = await session.get(BackgroundJob, job_id, with_for_update=True)
        if job is None:
            return "missing"
        status = outcome["status"]
        if status == "succeeded":
            job.status, job.progress_pct, job.result = "succeeded", 100, outcome["result"]
            job.finished_at, job.message = now, job.message or "Completed."
        elif status == "cancelled":
            job.status, job.finished_at, job.message = "cancelled", now, "Cancelled."
        elif status == "retryable" and attempt < max_attempts and not job.cancel_requested:
            retry_in = backoff_seconds(attempt)
            job.status = "retrying"
            job.error_code, job.error_message = outcome["code"], outcome["message"]
            job.next_attempt_at = now + timedelta(seconds=retry_in)
            job.enqueued_at = now
        else:
            job.status, job.finished_at = "failed", now
            job.error_code, job.error_message = outcome["code"], outcome["message"]
            job.error_detail_ref = outcome.get("ref")
            job.dead_lettered = status == "retryable"
        final = job.status
        queue = job.queue
        snapshot = job_snapshot(job)
    await publish(job_id, {"event": "status", **snapshot})
    if retry_in is not None:
        send_to_broker(job_id, queue, countdown=retry_in)
    log.info("job_finished", job_id=str(job_id), status=final, attempt=attempt)
    return str(final)


async def sweep(maker: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Re-deliver undelivered or due jobs; recover jobs whose worker died."""
    s = get_settings()
    now = _now()
    stale_enqueue = now - timedelta(seconds=s.job_outbox_stale_seconds)
    stale_heartbeat = now - timedelta(seconds=s.job_heartbeat_stale_seconds)
    to_send: list[tuple[uuid.UUID, str]] = []
    recovered = failed = 0
    sys = _Sys(maker)
    async with sys.tx() as session:
        # Serialise sweepers across beat replicas.
        got_lock = await session.scalar(text("SELECT pg_try_advisory_xact_lock(727274)"))
        if not got_lock:
            return {"dispatched": 0, "recovered": 0, "failed": 0}
        pending = await session.scalars(
            select(BackgroundJob)
            .where(
                BackgroundJob.status == "pending",
                (BackgroundJob.enqueued_at.is_(None)) | (BackgroundJob.enqueued_at < stale_enqueue),
            )
            .limit(500)
        )
        due = await session.scalars(
            select(BackgroundJob)
            .where(
                BackgroundJob.status == "retrying",
                BackgroundJob.next_attempt_at < now - timedelta(seconds=s.job_outbox_stale_seconds),
                BackgroundJob.enqueued_at < stale_enqueue,
            )
            .limit(500)
        )
        for job in [*pending, *due]:
            job.enqueued_at = now
            to_send.append((job.id, job.queue))
        lost = await session.scalars(
            select(BackgroundJob)
            .where(BackgroundJob.status == "running", BackgroundJob.heartbeat_at < stale_heartbeat)
            .limit(500)
        )
        for job in lost:
            if job.attempts < job.max_attempts:
                job.status, job.enqueued_at = "pending", now
                job.error_code, job.error_message = "worker_lost", "Processing was interrupted; retrying."
                to_send.append((job.id, job.queue))
                recovered += 1
            else:
                job.status, job.finished_at, job.dead_lettered = "failed", now, True
                job.error_code, job.error_message = "worker_lost", "Processing was interrupted repeatedly."
                failed += 1
    for job_id, queue in to_send:
        send_to_broker(job_id, queue)
    return {"dispatched": len(to_send), "recovered": recovered, "failed": failed}
