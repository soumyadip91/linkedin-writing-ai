"""CSRF, origin checks, security headers, error format and health endpoints."""

from __future__ import annotations

import httpx

from app.core.config import get_settings
from app.domain.email.sender import MemoryEmailSender
from tests.conftest import TEST_PASSWORD, csrf_headers, register_and_login


async def test_state_changing_requests_require_csrf_token(client: httpx.AsyncClient) -> None:
    body = {"email": "csrf@example.com", "password": TEST_PASSWORD}
    no_token = await client.post("/api/v1/auth/login", json=body)
    assert no_token.status_code == 403 and no_token.json()["code"] == "csrf_failed"

    await client.get("/api/v1/auth/csrf")
    mismatched = await client.post("/api/v1/auth/login", json=body, headers={"X-CSRF-Token": "not-the-cookie"})
    assert mismatched.status_code == 403 and mismatched.json()["code"] == "csrf_failed"


async def test_header_without_cookie_is_rejected(client: httpx.AsyncClient) -> None:
    headers = await csrf_headers(client)
    client.cookies.clear()
    r = await client.post("/api/v1/auth/password/forgot", json={"email": "x@example.com"}, headers=headers)
    assert r.status_code == 403


async def test_foreign_origin_is_rejected(client: httpx.AsyncClient) -> None:
    headers = await csrf_headers(client)
    r = await client.post(
        "/api/v1/auth/password/forgot",
        json={"email": "x@example.com"},
        headers={**headers, "Origin": "https://evil.example"},
    )
    assert r.status_code == 403 and r.json()["code"] == "origin_not_allowed"
    ok = await client.post(
        "/api/v1/auth/password/forgot",
        json={"email": "x@example.com"},
        headers={**headers, "Origin": "http://localhost:3000"},
    )
    assert ok.status_code == 202


async def test_cors_allows_only_configured_origin(client: httpx.AsyncClient) -> None:
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-csrf-token"}
    good = await client.options("/api/v1/auth/login", headers={"Origin": "http://localhost:3000", **preflight})
    assert good.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert good.headers.get("access-control-allow-credentials") == "true"
    bad = await client.options("/api/v1/auth/login", headers={"Origin": "https://evil.example", **preflight})
    assert "access-control-allow-origin" not in bad.headers


async def test_security_headers_and_request_id(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/health/live")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "referrer-policy" in r.headers
    assert r.headers.get("x-request-id")
    echoed = await client.get("/api/v1/health/live", headers={"X-Request-ID": "abc-12345"})
    assert echoed.headers["x-request-id"] == "abc-12345"
    injected = await client.get("/api/v1/health/live", headers={"X-Request-ID": "bad id\twith spaces" * 10})
    assert injected.headers["x-request-id"] != "bad id\twith spaces" * 10


async def test_cookies_are_http_only(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    headers = await csrf_headers(client)
    await client.post(
        "/api/v1/auth/register",
        json={"email": "cookie@example.com", "password": TEST_PASSWORD, "display_name": "C"},
        headers=headers,
    )
    r = await client.post(
        "/api/v1/auth/login", json={"email": "cookie@example.com", "password": TEST_PASSWORD}, headers=headers
    )
    set_cookies = r.headers.get_list("set-cookie")
    s = get_settings()
    for name in (s.access_cookie_name, s.refresh_cookie_name):
        cookie = next(c for c in set_cookies if c.startswith(f"{name}="))
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie or "SameSite=Lax" in cookie


async def test_unknown_route_and_validation_use_problem_json(client: httpx.AsyncClient) -> None:
    r = await client.get("/api/v1/does-not-exist")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")
    headers = await csrf_headers(client)
    bad = await client.post("/api/v1/auth/login", json={"email": "not-an-email"}, headers=headers)
    assert bad.status_code == 422
    body = bad.json()
    assert body["status"] == 422 and "errors" in body
    # Submitted values (which could be passwords) are never echoed back.
    assert "not-an-email" not in bad.text


async def test_health_endpoints(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/v1/health/live")).json() == {"status": "ok"}
    r = await client.get("/api/v1/health/ready")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["checks"]["database"] == "ok"
    assert body["checks"]["database_role"] == "ok"
    assert body["checks"]["redis"] == "ok"
    assert body["checks"]["migrations"].startswith("at ")


async def test_rate_limit_blocks_login_bursts(
    client: httpx.AsyncClient, outbox: MemoryEmailSender, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    from app.core.rate_limit import LOGIN_PER_IP

    monkeypatch.setattr(get_settings(), "rate_limit_enabled", True)
    await register_and_login(client, outbox, "rl@example.com")
    headers = await csrf_headers(client)
    codes = []
    for _ in range(LOGIN_PER_IP.max_requests + 2):
        r = await client.post(
            "/api/v1/auth/login", json={"email": "rl@example.com", "password": "wrong-password-x1"}, headers=headers
        )
        codes.append(r.status_code)
        if r.status_code == 429:
            assert int(r.headers["retry-after"]) > 0
    assert 429 in codes
