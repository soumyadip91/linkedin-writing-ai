"""Celery task entry points. Each task runs its own event loop and a NullPool engine."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TypeVar

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.db import create_worker_engine, set_system_context
from app.core.logging import configure_logging
from app.domain.account_data import deletion as account_deletion  # noqa: F401 - registers account purge
from app.domain.account_data import export as account_export
from app.domain.dna import pipeline as dna_pipeline  # noqa: F401 - registers Writing DNA handlers
from app.domain.generation import pipeline as generation_pipeline  # noqa: F401 - registers generation handlers
from app.domain.jobs.service import create_job, send_to_broker
from app.domain.research import pipeline as research_pipeline  # noqa: F401 - registers research handlers
from app.domain.resources import pipeline  # noqa: F401 - registers resource handlers
from app.intelligence.professional_mastery import publish as mastery_publish  # noqa: F401 - registers PWM handlers
from app.workers import handlers  # noqa: F401 - registers handlers
from app.workers.celery_app import celery_app
from app.workers.handlers import AUTH_PURGE
from app.workers.runner import execute_job, sweep

T = TypeVar("T")

_settings = get_settings()
configure_logging(_settings.log_level, _settings.log_json)


def _run[T](fn: Callable[[async_sessionmaker[AsyncSession]], Awaitable[T]]) -> T:
    async def main() -> T:
        engine = create_worker_engine()
        try:
            return await fn(async_sessionmaker(engine, expire_on_commit=False))
        finally:
            await engine.dispose()

    return asyncio.run(main())


@celery_app.task(name="app.workers.tasks.run_job")
def run_job(job_id: str) -> str:
    return _run(lambda maker: execute_job(uuid.UUID(job_id), maker))


@celery_app.task(name="app.workers.tasks.sweep_jobs")
def sweep_jobs() -> dict[str, int]:
    return _run(sweep)


def _schedule_daily(job_type: str) -> str:
    async def create(maker: async_sessionmaker[AsyncSession]) -> tuple[uuid.UUID, str]:
        async with maker() as session, session.begin():
            await set_system_context(session)
            job = await create_job(
                session,
                job_type=job_type,
                queue="maintenance",
                workspace_id=None,
                created_by=None,
                idempotency_key=f"{job_type}:{datetime.now(UTC).date().isoformat()}",
            )
            return job.id, job.queue

    job_id, queue = _run(create)
    send_to_broker(job_id, queue)
    return str(job_id)


@celery_app.task(name="app.workers.tasks.schedule_auth_purge")
def schedule_auth_purge() -> str:
    return _schedule_daily(AUTH_PURGE)


@celery_app.task(name="app.workers.tasks.schedule_export_expiry")
def schedule_export_expiry() -> str:
    return _schedule_daily(account_export.EXPIRE_EXPORTS)
