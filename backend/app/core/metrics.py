"""Prometheus metrics (DEVELOPMENT.md §5.3).

Two kinds of numbers are exposed at `/metrics`:

- **Per API process**, counted as requests are served: request count and latency per route template (never the
  raw path, so ids do not explode the label set) and status class.
- **Shared state**, read from the database at scrape time, so every API instance reports the same truth however
  many worker processes there are: jobs per queue and status, the age of the oldest waiting job per queue,
  dead-lettered and failed jobs in the last hour, and AI calls, errors and cost in the last hour.

The endpoint answers only with `Authorization: Bearer <METRICS_TOKEN>` and does not exist when the token is unset.
It is served at the API's root, not under /api, so the web app's proxy never exposes it. No label carries user
content, ids or emails.
"""

from __future__ import annotations

import hmac
import time
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.config import get_settings
from app.core.db import system_session

REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS = Counter(
    "wi_http_requests",
    "HTTP requests served, by route template and status class.",
    ["method", "route", "status"],
    registry=REGISTRY,
)
HTTP_LATENCY = Histogram(
    "wi_http_request_duration_seconds",
    "Time to serve a request, by route template.",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 0.8, 1.0, 1.5, 2.5, 5.0, 10.0),
    registry=REGISTRY,
)
JOBS = Gauge(
    "wi_jobs",
    "Background jobs by queue and status (excluding finished ones older than a day).",
    ["queue", "status"],
    registry=REGISTRY,
)
JOB_OLDEST_WAIT = Gauge(
    "wi_job_oldest_wait_seconds", "Age of the oldest job waiting to start, per queue.", ["queue"], registry=REGISTRY
)
JOBS_DEAD_LETTERED = Gauge(
    "wi_jobs_dead_lettered_last_hour", "Jobs dead-lettered in the last hour, per type.", ["type"], registry=REGISTRY
)
JOBS_FAILED = Gauge(
    "wi_jobs_failed_last_hour", "Jobs that failed in the last hour, per type.", ["type"], registry=REGISTRY
)
JOBS_FINISHED = Gauge(
    "wi_jobs_finished_last_hour", "Jobs that finished in the last hour, per type.", ["type"], registry=REGISTRY
)
AI_CALLS = Gauge(
    "wi_ai_calls_last_hour",
    "AI provider calls in the last hour, by provider, task and outcome.",
    ["provider", "task", "outcome"],
    registry=REGISTRY,
)
AI_COST = Gauge(
    "wi_ai_cost_usd_last_hour", "AI and search cost in the last hour, in US dollars.", ["provider"], registry=REGISTRY
)
AI_LATENCY_P95 = Gauge(
    "wi_ai_latency_p95_seconds_last_hour",
    "95th percentile AI call latency in the last hour.",
    ["provider", "task"],
    registry=REGISTRY,
)
SCRAPE_OK = Gauge("wi_metrics_database_scrape_ok", "1 when the database figures above were read.", registry=REGISTRY)
BUILD = Gauge("wi_build_info", "The running build.", ["release", "environment"], registry=REGISTRY)


def register_route_templates(app: Any) -> None:
    """Map each endpoint to its full path template, prefixes included.

    FastAPI records the matched route in the request scope with the path it was declared with inside its own
    router (`/content/{draft_id}`), without the prefixes added by `include_router`. The full template is resolved
    once here so the label reads `/api/v1/content/{draft_id}`.
    """
    templates: dict[int, str] = {}
    for route in app.routes:
        contexts = getattr(route, "effective_route_contexts", None)
        if callable(contexts):
            for ctx in contexts():
                original = getattr(ctx, "original_route", None)
                path = getattr(ctx, "path_format", None)
                if original is not None and isinstance(path, str):
                    templates[id(original)] = path
        elif isinstance(getattr(route, "path", None), str):
            templates[id(route)] = route.path
    app.state.route_templates = templates


def route_label(request: Request) -> str:
    """The matched route template (`/api/v1/content/{draft_id}`), or `unmatched` for 404s and the like."""
    route = request.scope.get("route")
    if route is None:
        return "unmatched"
    templates: dict[int, str] = getattr(request.app.state, "route_templates", {})
    path = templates.get(id(route), getattr(route, "path", None))
    return path if isinstance(path, str) else "unmatched"


def observe_request(request: Request, status_code: int, elapsed_seconds: float) -> None:
    if request.url.path == "/metrics":
        return
    route = route_label(request)
    HTTP_REQUESTS.labels(request.method, route, f"{status_code // 100}xx").inc()
    HTTP_LATENCY.labels(request.method, route).observe(elapsed_seconds)


# All figures are aggregates; nothing here reads user content.
_JOBS_SQL = text(
    """
    SELECT queue, status, count(*) FROM background_jobs
    WHERE status NOT IN ('succeeded', 'failed', 'cancelled') OR finished_at > now() - interval '1 day'
    GROUP BY queue, status
    """
)
_WAIT_SQL = text(
    """
    SELECT queue, extract(epoch FROM now() - min(coalesce(next_attempt_at, enqueued_at, created_at)))
    FROM background_jobs
    WHERE status IN ('pending', 'retrying') AND coalesce(next_attempt_at, now()) <= now()
    GROUP BY queue
    """
)
_HOUR_SQL = text(
    """
    SELECT type,
           count(*) FILTER (WHERE dead_lettered),
           count(*) FILTER (WHERE status = 'failed'),
           count(*)
    FROM background_jobs
    WHERE finished_at > now() - interval '1 hour'
    GROUP BY type
    """
)
_AI_SQL = text(
    """
    SELECT provider, task, outcome, count(*), sum(cost_usd),
           percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)
    FROM ai_usage WHERE created_at > now() - interval '1 hour'
    GROUP BY provider, task, outcome
    """
)


async def refresh_shared_state() -> None:
    for gauge in (
        JOBS,
        JOB_OLDEST_WAIT,
        JOBS_DEAD_LETTERED,
        JOBS_FAILED,
        JOBS_FINISHED,
        AI_CALLS,
        AI_COST,
        AI_LATENCY_P95,
    ):
        gauge.clear()
    try:
        async with system_session() as session:
            await session.execute(text("SET LOCAL statement_timeout = '3s'"))
            for queue, status, n in await session.execute(_JOBS_SQL):
                JOBS.labels(queue, status).set(n)
            for queue, seconds in await session.execute(_WAIT_SQL):
                JOB_OLDEST_WAIT.labels(queue).set(float(seconds or 0))
            for job_type, dead, failed, finished in await session.execute(_HOUR_SQL):
                JOBS_DEAD_LETTERED.labels(job_type).set(dead)
                JOBS_FAILED.labels(job_type).set(failed)
                JOBS_FINISHED.labels(job_type).set(finished)
            cost: dict[str, float] = {}
            for provider, task, outcome, n, total, p95 in await session.execute(_AI_SQL):
                AI_CALLS.labels(provider, task, outcome).set(n)
                cost[provider] = cost.get(provider, 0.0) + float(total or 0)
                if outcome in ("ok", "fallback") and p95 is not None:
                    AI_LATENCY_P95.labels(provider, task).set(float(p95) / 1000)
            for provider, total in cost.items():
                AI_COST.labels(provider).set(total)
        SCRAPE_OK.set(1)
    except Exception:  # noqa: BLE001 - a metrics scrape must not fail because the database is down
        SCRAPE_OK.set(0)


def _authorized(request: Request) -> bool:
    token = get_settings().metrics_token
    if token is None:
        return False
    supplied = request.headers.get("authorization", "")
    expected = f"Bearer {token.get_secret_value()}"
    return hmac.compare_digest(supplied.encode(), expected.encode())


async def metrics_endpoint(request: Request) -> Response:
    settings = get_settings()
    if settings.metrics_token is None:
        return Response(status_code=404)
    if not _authorized(request):
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    started = time.perf_counter()
    BUILD.clear()
    BUILD.labels(settings.release or "unknown", settings.app_env.value).set(1)
    await refresh_shared_state()
    body = generate_latest(REGISTRY)
    return Response(
        body,
        media_type=CONTENT_TYPE_LATEST,
        headers={
            "Cache-Control": "no-store",
            "X-Scrape-Duration-Ms": str(round((time.perf_counter() - started) * 1000)),
        },
    )


async def forwarded_for_endpoint(request: Request) -> Response:
    """Operator check for TRUSTED_PROXY_HOPS (docs/runbooks/deploy.md).

    Served under /api so the request takes the same path through the platform edge and the web app's proxy as user
    traffic. Call it from a machine whose public IP you know: `client_ip` must equal that IP. Protected like
    /metrics, and absent when METRICS_TOKEN is unset.
    """
    from app.core.rate_limit import client_ip  # local import: rate_limit imports the Redis client

    if get_settings().metrics_token is None:
        return Response(status_code=404)
    if not _authorized(request):
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    forwarded = request.headers.get("x-forwarded-for")
    return JSONResponse(
        {
            "peer": request.client.host if request.client else None,
            "x_forwarded_for": [e.strip() for e in forwarded.split(",")] if forwarded else [],
            "trusted_proxy_hops": get_settings().trusted_proxy_hops,
            "client_ip": client_ip(request),
        },
        headers={"Cache-Control": "no-store"},
    )
