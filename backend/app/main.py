"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import account, auth, content, dna, health, jobs, learning, mastery, overview, research, resources
from app.core.config import get_settings
from app.core.csrf import CsrfMiddleware
from app.core.db import get_engine
from app.core.error_reporting import init_error_reporting
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.metrics import forwarded_for_endpoint, metrics_endpoint, register_route_templates
from app.core.request_context import RequestContextMiddleware


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await get_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_error_reporting("api", settings)
    app = FastAPI(
        title=f"{settings.app_name} API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production_like else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.app_env == "production" else "/api/openapi.json",
    )
    register_error_handlers(app)

    # Middleware order: the last added runs first. CORS must see the request before CSRF so
    # preflight requests are answered; request context wraps everything.
    app.add_middleware(CsrfMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID", "Idempotency-Key", "Last-Event-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )
    app.add_middleware(RequestContextMiddleware, hsts=settings.cookie_secure)

    v1 = APIRouter(prefix="/api/v1")
    for module in (auth, account, jobs, resources, dna, mastery, research, content, learning, overview, health):
        v1.include_router(module.router)
    app.include_router(v1)
    # Outside /api, so the web app's proxy never forwards it; protected by METRICS_TOKEN (app/core/metrics.py).
    app.add_route("/metrics", metrics_endpoint, methods=["GET"], include_in_schema=False)
    # Under /api on purpose: it must arrive through the same proxies as user traffic to measure them.
    app.add_route("/api/v1/ops/forwarded-for", forwarded_for_endpoint, methods=["GET"], include_in_schema=False)
    register_route_templates(app)
    return app


app = create_app()
