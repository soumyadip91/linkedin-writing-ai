from __future__ import annotations

from celery import Celery
from kombu import Queue  # type: ignore[attr-defined]  # kombu ships without type exports

from app.core.config import get_settings
from app.core.error_reporting import init_error_reporting
from app.domain.jobs.service import QUEUES

settings = get_settings()
init_error_reporting("worker", settings)

celery_app = Celery("writing_intelligence", broker=settings.broker_url)
celery_app.conf.update(
    task_queues=[Queue(q) for q in QUEUES],
    task_default_queue="maintenance",
    task_acks_late=True,  # redeliver if a worker dies mid-task
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,  # long tasks: do not hoard messages
    task_ignore_result=True,  # job state lives in PostgreSQL
    broker_transport_options={"visibility_timeout": 3 * 3600},
    broker_connection_retry_on_startup=True,
    task_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "sweep-undelivered-jobs": {"task": "app.workers.tasks.sweep_jobs", "schedule": 30.0},
        "purge-expired-auth": {"task": "app.workers.tasks.schedule_auth_purge", "schedule": 24 * 3600.0},
        "expire-data-exports": {"task": "app.workers.tasks.schedule_export_expiry", "schedule": 24 * 3600.0},
    },
)
celery_app.autodiscover_tasks(["app.workers"], related_name="tasks", force=True)
