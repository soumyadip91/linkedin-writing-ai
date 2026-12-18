"""Durable job runner, sweeper, cancellation, SSE and the auth purge handler (real PostgreSQL + Redis)."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select, update

from app.core.db import get_sessionmaker, system_session
from app.domain.jobs import service as jobs
from app.models import AuthenticationSession, BackgroundJob
from app.workers import handlers, runner
from app.workers.registry import JobContext, JobError, RetryableJobError, job_handler

CALLS: dict[str, int] = {}


@job_handler("test.succeed", queue="maintenance", timeout_seconds=10)
async def _succeed(ctx: JobContext) -> dict[str, Any]:
    await ctx.progress(50, "half", "Halfway")
    return {"echo": ctx.payload.get("value")}


@job_handler("test.fail", queue="maintenance", timeout_seconds=10)
async def _fail(ctx: JobContext) -> None:
    raise JobError("bad_input", "The input could not be processed.")


@job_handler("test.flaky", queue="maintenance", timeout_seconds=10)
async def _flaky(ctx: JobContext) -> None:
    raise RetryableJobError("provider_down", "Provider unavailable.")


@job_handler("test.crash", queue="maintenance", timeout_seconds=10)
async def _crash(ctx: JobContext) -> None:
    raise RuntimeError("secret internal detail")


@job_handler("test.slow", queue="maintenance", timeout_seconds=1)
async def _slow(ctx: JobContext) -> None:
    await asyncio.sleep(5)


@job_handler("test.cancel_midway", queue="maintenance", timeout_seconds=10)
async def _cancel_midway(ctx: JobContext) -> None:
    async with system_session() as s:
        await s.execute(update(BackgroundJob).where(BackgroundJob.id == ctx.job_id).values(cancel_requested=True))
    await ctx.progress(40, "work")
    raise AssertionError("progress() must raise JobCancelled once cancellation is requested")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[uuid.UUID, str, int | None]]:
    """Capture broker deliveries instead of talking to Celery."""
    calls: list[tuple[uuid.UUID, str, int | None]] = []

    def fake_send(job_id: uuid.UUID, queue: str, countdown: int | None = None) -> bool:
        calls.append((job_id, queue, countdown))
        return True

    monkeypatch.setattr(jobs, "send_to_broker", fake_send)
    monkeypatch.setattr(runner, "send_to_broker", fake_send)
    return calls


async def _create(job_type: str, *, max_attempts: int = 3, payload: dict[str, Any] | None = None) -> uuid.UUID:
    async with system_session() as s:
        job = await jobs.create_job(
            s,
            job_type=job_type,
            queue="maintenance",
            workspace_id=None,
            created_by=None,
            payload=payload,
            max_attempts=max_attempts,
        )
        return job.id


async def _get(job_id: uuid.UUID) -> BackgroundJob:
    async with system_session() as s:
        job = await s.get(BackgroundJob, job_id)
        assert job is not None
        return job


async def test_success_records_result_and_progress(sent: list[Any]) -> None:
    job_id = await _create("test.succeed", payload={"value": 7})
    assert await runner.execute_job(job_id, get_sessionmaker()) == "succeeded"
    job = await _get(job_id)
    assert job.status == "succeeded" and job.result == {"echo": 7}
    assert job.progress_pct == 100 and job.attempts == 1
    assert job.started_at and job.finished_at
    # Running a finished job again is a no-op (idempotent redelivery).
    assert await runner.execute_job(job_id, get_sessionmaker()) == "succeeded"
    assert (await _get(job_id)).attempts == 1


async def test_permanent_failure_is_not_retried(sent: list[Any]) -> None:
    job_id = await _create("test.fail")
    assert await runner.execute_job(job_id, get_sessionmaker()) == "failed"
    job = await _get(job_id)
    assert (job.error_code, job.error_message) == ("bad_input", "The input could not be processed.")
    assert job.dead_lettered is False
    assert sent == []


async def test_unhandled_errors_are_hidden_from_users(sent: list[Any]) -> None:
    job_id = await _create("test.crash")
    assert await runner.execute_job(job_id, get_sessionmaker()) == "failed"
    job = await _get(job_id)
    assert job.error_code == "internal_error"
    assert "secret" not in (job.error_message or "")
    assert job.error_detail_ref


async def test_retryable_failure_backs_off_then_dead_letters(sent: list[Any]) -> None:
    job_id = await _create("test.flaky", max_attempts=2)
    assert await runner.execute_job(job_id, get_sessionmaker()) == "retrying"
    job = await _get(job_id)
    assert job.next_attempt_at is not None
    assert sent == [(job_id, "maintenance", 30)]

    assert await runner.execute_job(job_id, get_sessionmaker()) == "failed"
    job = await _get(job_id)
    assert job.dead_lettered is True and job.attempts == 2
    assert len(sent) == 1  # no further retry


async def test_timeout_is_retryable(sent: list[Any]) -> None:
    job_id = await _create("test.slow", max_attempts=1)
    assert await runner.execute_job(job_id, get_sessionmaker()) == "failed"
    job = await _get(job_id)
    assert job.error_code == "timeout" and job.dead_lettered is True


async def test_unknown_job_type_fails_cleanly(sent: list[Any]) -> None:
    job_id = await _create("test.does_not_exist")
    assert await runner.execute_job(job_id, get_sessionmaker()) == "failed"
    assert (await _get(job_id)).error_code == "unknown_job_type"


async def test_cancel_before_start_and_during_run(sent: list[Any]) -> None:
    pending = await _create("test.succeed")
    async with system_session() as s:
        job = await s.get(BackgroundJob, pending)
        assert job is not None
        await jobs.request_cancel(s, job)
    assert (await _get(pending)).status == "cancelled"
    assert await runner.execute_job(pending, get_sessionmaker()) == "cancelled"

    running = await _create("test.cancel_midway")
    assert await runner.execute_job(running, get_sessionmaker()) == "cancelled"
    assert (await _get(running)).status == "cancelled"


async def test_idempotency_key_returns_existing_job() -> None:
    async with system_session() as s:
        first = await jobs.create_job(
            s, job_type="test.succeed", queue="maintenance", workspace_id=None, created_by=None, idempotency_key="k1"
        )
        second = await jobs.create_job(
            s, job_type="test.succeed", queue="maintenance", workspace_id=None, created_by=None, idempotency_key="k1"
        )
    assert first.id == second.id
    with pytest.raises(ValueError, match="Unknown queue"):
        async with system_session() as s:
            await jobs.create_job(s, job_type="x", queue="nope", workspace_id=None, created_by=None)


async def test_sweeper_redelivers_and_recovers(sent: list[Any]) -> None:
    undelivered = await _create("test.succeed")
    lost_retry = await _create("test.succeed", max_attempts=3)
    lost_final = await _create("test.succeed", max_attempts=1)
    old = datetime.now(UTC) - timedelta(hours=1)
    async with system_session() as s:
        await s.execute(
            update(BackgroundJob)
            .where(BackgroundJob.id.in_([lost_retry, lost_final]))
            .values(status="running", attempts=1, heartbeat_at=old, started_at=old)
        )
    result = await runner.sweep(get_sessionmaker())
    assert result == {"dispatched": 2, "recovered": 1, "failed": 1}
    assert {job_id for job_id, _, _ in sent} == {undelivered, lost_retry}
    assert (await _get(lost_retry)).status == "pending"
    final = await _get(lost_final)
    assert final.status == "failed" and final.dead_lettered and final.error_code == "worker_lost"

    # Freshly delivered jobs are not re-sent on the next sweep.
    sent.clear()
    assert (await runner.sweep(get_sessionmaker()))["dispatched"] == 0


async def test_progress_is_published_to_redis(sent: list[Any]) -> None:
    from app.core.redis import get_redis

    job_id = await _create("test.succeed")
    pubsub = get_redis().pubsub()
    await pubsub.subscribe(jobs.channel(job_id))
    try:
        await runner.execute_job(job_id, get_sessionmaker())
        events = []
        for _ in range(20):
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2)
            if message:
                events.append(json.loads(message["data"]))
    finally:
        await pubsub.unsubscribe()
        await pubsub.aclose()
    kinds = [(e["event"], e.get("status") or e.get("current_step")) for e in events]
    assert ("status", "running") in kinds and ("progress", "half") in kinds and ("status", "succeeded") in kinds
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)


async def test_sse_stream_for_finished_job(make_account, sent: list[Any]) -> None:  # type: ignore[no-untyped-def]
    account = await make_account("sse@example.com")
    async with system_session() as s:
        job = await jobs.create_job(
            s,
            job_type="test.succeed",
            queue="maintenance",
            workspace_id=account.workspace_id,
            created_by=account.user_id,
        )
    await runner.execute_job(job.id, get_sessionmaker())
    r = await account.client.get(f"/api/v1/jobs/{job.id}/events")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "event: status" in r.text and '"status": "succeeded"' in r.text


async def test_cancel_via_api(make_account) -> None:  # type: ignore[no-untyped-def]
    account = await make_account("cancel@example.com")
    async with system_session() as s:
        job = await jobs.create_job(
            s,
            job_type="test.succeed",
            queue="maintenance",
            workspace_id=account.workspace_id,
            created_by=account.user_id,
        )
    r = await account.client.post(f"/api/v1/jobs/{job.id}/cancel", headers=account.headers)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"


async def test_auth_purge_handler(make_account, sent: list[Any]) -> None:  # type: ignore[no-untyped-def]
    await make_account("purge@example.com")
    async with system_session() as s:
        await s.execute(
            update(AuthenticationSession).values(
                revoked_at=datetime.now(UTC) - timedelta(days=40), revoked_reason="logout"
            )
        )
    job_id = await _create(handlers.AUTH_PURGE)
    assert await runner.execute_job(job_id, get_sessionmaker()) == "succeeded"
    result = (await _get(job_id)).result
    assert result is not None and result["sessions_deleted"] >= 1
    async with system_session() as s:
        assert list(await s.scalars(select(AuthenticationSession))) == []
