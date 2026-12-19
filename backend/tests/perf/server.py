"""API process for the load tests (docs/PERFORMANCE.md). Never for any other use.

It is the production application with one substitution: the embedding provider is the deterministic hashing
embedder from the test suite, so semantic and hybrid search run their real database path without calling a paid
API (the provider's own latency is excluded from the measurement and stated as such). Rate limits are off so one
load generator can reach the target rate; argon2 keeps its production cost.

    APP_ENV=test EMAIL_BACKEND=memory RATE_LIMIT_ENABLED=false LOG_LEVEL=WARNING \\
    DATABASE_URL=postgresql+asyncpg://writing_ai:writing_ai@127.0.0.1:5432/writing_ai_e2e \\
    uv run uvicorn tests.perf.server:create --factory --workers 2 --port 8200 --no-access-log
"""

from __future__ import annotations

from urllib.parse import urlparse

from fastapi import FastAPI

from app.ai import registry
from app.core.config import AppEnv, get_settings
from app.main import create_app
from tests.resource_support import FakeEmbeddings


def create() -> FastAPI:
    settings = get_settings()
    database = urlparse(settings.database_url.replace("+asyncpg", "")).path.lstrip("/")
    if settings.app_env is not AppEnv.TEST or not database.endswith(("_e2e", "_perf")):
        raise SystemExit("Refusing to start: needs APP_ENV=test and a *_e2e or *_perf database.")
    registry.register_embedding_provider(FakeEmbeddings())  # type: ignore[arg-type]
    return create_app()
