"""Metrics endpoint and error-reporting scrubbing (Phase 9, DEVELOPMENT.md §5.3)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from app.core import error_reporting
from app.core.config import Settings, get_settings
from app.core.db import system_session
from app.domain.jobs.service import create_job

TOKEN = "m" * 40


@pytest.fixture
def metrics_token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(get_settings(), "metrics_token", SecretStr(TOKEN))
    return TOKEN


async def test_metrics_do_not_exist_without_a_token(client) -> None:  # type: ignore[no-untyped-def]
    assert get_settings().metrics_token is None
    assert (await client.get("/metrics")).status_code == 404


async def test_metrics_require_the_token(client, metrics_token: str) -> None:  # type: ignore[no-untyped-def]
    assert (await client.get("/metrics")).status_code == 401
    wrong = await client.get("/metrics", headers={"Authorization": "Bearer " + "x" * 40})
    assert wrong.status_code == 401
    # Not reachable through the web app's /api proxy either.
    assert (await client.get("/api/metrics")).status_code == 404


async def test_metrics_report_route_templates_and_shared_job_state(  # type: ignore[no-untyped-def]
    client, metrics_token: str, make_account
) -> None:
    account = await make_account("metrics-person@example.com")
    draft_id = "0192a6b2-0000-7000-8000-000000000abc"
    await account.client.get(f"/api/v1/content/{draft_id}")
    async with system_session() as session:
        await create_job(session, job_type="maintenance.test", queue="maintenance", workspace_id=None, created_by=None)

    r = await client.get("/metrics", headers={"Authorization": f"Bearer {metrics_token}"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    body = r.text
    assert 'route="/api/v1/content/{draft_id}"' in body
    assert 'wi_http_request_duration_seconds_bucket{le="0.3",method="GET",route="/api/v1/content/{draft_id}"}' in body
    assert 'wi_jobs{queue="maintenance",status="pending"} 1.0' in body
    assert 'wi_job_oldest_wait_seconds{queue="maintenance"}' in body
    assert "wi_metrics_database_scrape_ok 1.0" in body
    # No ids, emails or paths with values in any label.
    assert draft_id not in body
    assert "metrics-person" not in body
    assert 'route="/metrics"' not in body


async def test_forwarded_for_check_is_token_protected_and_reports_the_client(  # type: ignore[no-untyped-def]
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = "/api/v1/ops/forwarded-for"
    assert (await client.get(path)).status_code == 404  # absent without METRICS_TOKEN
    monkeypatch.setattr(get_settings(), "metrics_token", SecretStr(TOKEN))
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 1)
    assert (await client.get(path, headers={"X-Forwarded-For": "203.0.113.9"})).status_code == 401
    r = await client.get(path, headers={"Authorization": f"Bearer {TOKEN}", "X-Forwarded-For": "1.2.3.4, 203.0.113.9"})
    assert r.status_code == 200
    body = r.json()
    assert body["x_forwarded_for"] == ["1.2.3.4", "203.0.113.9"]
    assert body["client_ip"] == "203.0.113.9"
    assert body["trusted_proxy_hops"] == 1
    assert r.headers["cache-control"] == "no-store"


def test_production_requires_a_strong_metrics_token() -> None:
    base: dict[str, Any] = {
        "app_env": "production",
        "jwt_secret": "s" * 40,
        "cookie_secure": True,
        "email_backend": "smtp",
        "storage_backend": "s3",
    }
    Settings(**base)
    with pytest.raises(ValidationError, match="METRICS_TOKEN"):
        Settings(**base, metrics_token="short")


def test_error_reports_carry_no_user_content() -> None:
    event: dict[str, Any] = {
        "request": {
            "url": "https://api.example.com/api/v1/content/abc?q=secret+topic",
            "data": {"text": "my private draft"},
            "cookies": {"wi_access": "token"},
            "query_string": "q=secret+topic",
            "headers": {"Authorization": "Bearer abc", "Cookie": "x", "User-Agent": "UA", "X-Request-ID": "r1"},
        },
        "user": {"email": "person@example.com"},
        "extra": {"body": "my private draft"},
        "logentry": {"message": "saving my private draft", "params": []},
        "breadcrumbs": {"values": [{"category": "log", "level": "info", "message": "my private draft"}]},
        "exception": {
            "values": [{"stacktrace": {"frames": [{"function": "f", "vars": {"text": "my private draft"}}]}}]
        },
    }
    scrubbed = error_reporting.scrub_event(event)
    flat = repr(scrubbed)
    assert "my private draft" not in flat and "secret" not in flat
    assert "person@example.com" not in flat and "Bearer" not in flat and "wi_access" not in flat
    assert scrubbed["request"]["url"] == "https://api.example.com/api/v1/content/abc"
    assert scrubbed["request"]["headers"] == {"User-Agent": "UA", "X-Request-ID": "r1"}


def test_error_reporting_is_off_without_a_dsn_and_private_with_one(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []
    import sentry_sdk

    monkeypatch.setattr(sentry_sdk, "init", lambda **kw: calls.append(kw))
    monkeypatch.setattr(sentry_sdk, "set_tag", lambda *a: None)
    settings = get_settings()
    assert error_reporting.init_error_reporting("api", settings) is False and calls == []

    monkeypatch.setattr(settings, "sentry_dsn", SecretStr("https://key@o0.ingest.sentry.io/1"))
    assert error_reporting.init_error_reporting("worker", settings) is True
    options = calls[0]
    assert options["send_default_pii"] is False
    assert options["include_local_variables"] is False
    assert options["max_request_body_size"] == "never"
    assert options["before_send"] is error_reporting.scrub_event
