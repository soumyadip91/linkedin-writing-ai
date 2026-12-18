"""API server for the browser end-to-end tests (frontend/e2e). Never for any other use.

It serves the real application against its own database (`writing_ai_e2e`) with the same provider doubles the
backend tests use: a deterministic writer instead of Anthropic, a fake web search and a fake page fetcher. No request
leaves the machine. There is no Celery worker: a loop in this process runs queued jobs one at a time, in order,
through the real job runner.

It also mounts a few helpers under `/__e2e__` (read the verification link sent by the in-memory mailer, grant the
admin role). They exist only in this process, never in the application.

Run (from backend/):  uv run python -m tests.e2e.server
It refuses to start unless APP_ENV=test and the database name ends in `_e2e`.
"""

from __future__ import annotations

import os

os.environ.update(
    {
        "APP_ENV": "test",
        "EMAIL_BACKEND": "memory",
        "LOG_JSON": "false",
        "LOG_LEVEL": "WARNING",
        "RATE_LIMIT_ENABLED": "false",
        "ARGON2_TIME_COST": "1",
        "ARGON2_MEMORY_COST_KIB": "8192",
        "STORAGE_BACKEND": "local",
        "STORAGE_LOCAL_DIR": os.environ.get("E2E_STORAGE_DIR", "/tmp/writing-ai-e2e-objects"),
    }
)
os.environ.setdefault("FRONTEND_URL", "http://localhost:3100")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3100")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://writing_ai:writing_ai@127.0.0.1:5432/writing_ai_e2e")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/14")
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("VOYAGE_API_KEY", None)

import asyncio
import re
import sys
from datetime import UTC, datetime
from urllib.parse import urlparse

import uvicorn
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, SecretStr
from sqlalchemy import or_, select

from app.ai import registry
from app.core.config import AppEnv, get_settings
from app.core.db import get_sessionmaker, system_session
from app.domain.email.sender import MemoryEmailSender, get_email_sender
from app.domain.research import pipeline as research_pipeline
from app.domain.research import search as search_mod
from app.domain.resources import pipeline as resource_pipeline
from app.intelligence.professional_mastery.seeding import import_seed
from app.models import BackgroundJob
from app.scripts.grant_role import run as grant_role
from app.workers import tasks  # noqa: F401 - registers every job handler
from app.workers.runner import execute_job
from tests.generation_support import GenerationWriter
from tests.research_support import FakeSearch, fake_fetcher

PORT = int(os.environ.get("E2E_API_PORT", "8100"))


def _guard() -> None:
    s = get_settings()
    database = urlparse(s.database_url.replace("+asyncpg", "")).path.lstrip("/")
    if s.app_env is not AppEnv.TEST or not database.endswith("_e2e"):
        sys.exit("Refusing to start: the E2E server needs APP_ENV=test and a database whose name ends in _e2e.")


def _install_doubles() -> None:
    s = get_settings()
    registry._providers.clear()
    registry.register_text_provider(GenerationWriter())  # type: ignore[arg-type]
    s.anthropic_api_key = SecretStr("e2e-fixture")
    s.dna_min_words = 150
    s.dna_established_words = 300
    search_mod._provider = None
    search_mod.register_search_provider(FakeSearch())
    research_pipeline.fetcher_factory = fake_fetcher
    resource_pipeline.fetcher_factory = fake_fetcher


helpers = APIRouter(prefix="/__e2e__", tags=["e2e"])


class EmailLink(BaseModel):
    url: str


@helpers.get("/email-link", response_model=EmailLink)
async def email_link(to: str, path: str = "/verify-email") -> EmailLink:
    sender = get_email_sender()
    assert isinstance(sender, MemoryEmailSender)
    for message in reversed(sender.outbox):
        if message.to.lower() != to.lower():
            continue
        match = re.search(rf"https?://\S+{re.escape(path)}\?token=[A-Za-z0-9_\-%]+", message.text_body)
        if match:
            return EmailLink(url=match.group(0))
    raise HTTPException(404, "No such email")


# A GET so the test can call it without a browser session or CSRF token. This router exists only in this
# test-only process and is bound to 127.0.0.1.
@helpers.get("/grant-role")
async def grant(email: str, role: str = "admin") -> dict[str, bool]:
    return {"ok": await grant_role(email, role, revoke=False) == 0}


async def run_jobs_forever(stop: asyncio.Event) -> None:
    """Run due jobs one at a time, oldest first, through the real runner (what a Celery worker would do)."""
    maker = get_sessionmaker()
    while not stop.is_set():
        async with system_session() as session:
            job_id = await session.scalar(
                select(BackgroundJob.id)
                .where(
                    or_(
                        BackgroundJob.status == "pending",
                        (BackgroundJob.status == "retrying") & (BackgroundJob.next_attempt_at <= datetime.now(UTC)),
                    )
                )
                .order_by(BackgroundJob.created_at)
                .limit(1)
            )
        if job_id is None:
            await asyncio.sleep(0.3)
            continue
        try:
            await execute_job(job_id, maker)
        except Exception as exc:  # noqa: BLE001 - keep the loop alive; the runner records the failure
            print(f"[e2e] job {job_id} raised {exc!r}", file=sys.stderr)


async def main() -> None:
    _guard()
    _install_doubles()
    from app.domain.jobs import service as jobs_service
    from app.main import create_app
    from app.workers import runner

    # Jobs are picked up by the loop below; there is no broker.
    def no_broker(job_id: object, queue: str, countdown: int | None = None) -> bool:
        return True

    jobs_service.send_to_broker = no_broker  # type: ignore[assignment]
    runner.send_to_broker = no_broker  # type: ignore[assignment]
    async with system_session() as session:
        await import_seed(session)

    app = create_app()
    app.include_router(helpers)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    stop = asyncio.Event()
    worker = asyncio.create_task(run_jobs_forever(stop))
    try:
        await server.serve()
    finally:
        stop.set()
        await worker


if __name__ == "__main__":
    asyncio.run(main())
