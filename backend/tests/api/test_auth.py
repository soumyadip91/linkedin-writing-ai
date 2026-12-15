"""End-to-end auth flows through the HTTP API (real PostgreSQL + Redis)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select, update

from app.core.config import get_settings
from app.core.db import system_session
from app.domain.email.sender import MemoryEmailSender
from app.models import AuditLog, AuthenticationSession, User
from tests.conftest import TEST_PASSWORD, csrf_headers, register_and_login, token_from

NEW_PASSWORD = "an-entirely-different-passphrase-77"


async def _audit_actions() -> list[str]:
    async with system_session() as s:
        return list(await s.scalars(select(AuditLog.action).order_by(AuditLog.created_at)))


async def test_full_registration_and_session_lifecycle(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    account = await register_and_login(client, outbox, "ada@example.com")
    me = (await client.get("/api/v1/auth/me")).json()
    assert me["email"] == "ada@example.com"
    assert me["email_verified"] is True
    assert me["roles"] == ["user"]
    assert me["workspace"]["kind"] == "personal" and me["workspace"]["role"] == "owner"
    assert me["profile"]["display_name"] == "ada"
    assert me["profile"]["ai_training_opt_in"] is False

    # Cookies are httpOnly and scoped; the refresh cookie is only sent to /api/v1/auth.
    s = get_settings()
    assert client.cookies.get(s.access_cookie_name)
    refresh_cookie = next(c for c in client.cookies.jar if c.name == s.refresh_cookie_name)
    assert refresh_cookie.path == "/api/v1/auth"

    r = await client.post("/api/v1/auth/logout", headers=account.headers)
    assert r.status_code == 204
    assert (await client.get("/api/v1/auth/me")).status_code == 401

    actions = await _audit_actions()
    for expected in ("auth.register", "auth.email_verified", "auth.login", "auth.logout"):
        assert expected in actions


async def test_register_response_is_identical_for_existing_email(
    client: httpx.AsyncClient, outbox: MemoryEmailSender
) -> None:
    headers = await csrf_headers(client)
    body = {"email": "dup@example.com", "password": TEST_PASSWORD, "display_name": "Dup"}
    first = await client.post("/api/v1/auth/register", json=body, headers=headers)
    second = await client.post("/api/v1/auth/register", json=body, headers=headers)
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    async with system_session() as s:
        assert len(list(await s.scalars(select(User).where(User.email == "dup@example.com")))) == 1


async def test_registration_rejects_weak_password(client: httpx.AsyncClient) -> None:
    headers = await csrf_headers(client)
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": "weak@example.com", "password": "password1234", "display_name": "W"},
        headers=headers,
    )
    assert r.status_code == 422
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_email_is_normalised(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    await register_and_login(client, outbox, "Mixed.Case@Example.com")
    assert (await client.get("/api/v1/auth/me")).json()["email"] == "mixed.case@example.com"


async def test_verification_token_is_single_use(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    await register_and_login(client, outbox, "once@example.com", verify=False)
    headers = await csrf_headers(client)
    token = token_from(outbox, "/verify-email")
    assert (await client.post("/api/v1/auth/verify-email", json={"token": token}, headers=headers)).status_code == 200
    again = await client.post("/api/v1/auth/verify-email", json={"token": token}, headers=headers)
    assert again.status_code == 422
    assert again.json()["code"] == "invalid_token"


async def test_unverified_user_can_sign_in_but_is_flagged(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    await register_and_login(client, outbox, "later@example.com", verify=False)
    assert (await client.get("/api/v1/auth/me")).json()["email_verified"] is False


async def test_login_errors_do_not_reveal_whether_account_exists(
    client: httpx.AsyncClient, outbox: MemoryEmailSender
) -> None:
    await register_and_login(client, outbox, "known@example.com")
    client.cookies.clear()
    headers = await csrf_headers(client)
    wrong = await client.post(
        "/api/v1/auth/login", json={"email": "known@example.com", "password": "wrong-password-123"}, headers=headers
    )
    missing = await client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-123"}, headers=headers
    )
    assert wrong.status_code == missing.status_code == 401
    assert wrong.json()["detail"] == missing.json()["detail"]
    assert wrong.json()["code"] == missing.json()["code"] == "invalid_credentials"


async def test_progressive_lockout(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    await register_and_login(client, outbox, "lock@example.com")
    client.cookies.clear()
    headers = await csrf_headers(client)
    limit = get_settings().login_max_failures_before_lock
    for _ in range(limit):
        r = await client.post(
            "/api/v1/auth/login", json={"email": "lock@example.com", "password": "not-the-password-1"}, headers=headers
        )
        assert r.status_code == 401
    # Even the correct password is refused while locked, with the same generic error.
    r = await client.post(
        "/api/v1/auth/login", json={"email": "lock@example.com", "password": TEST_PASSWORD}, headers=headers
    )
    assert r.status_code == 401 and r.json()["code"] == "invalid_credentials"
    async with system_session() as s:
        user = await s.scalar(select(User).where(User.email == "lock@example.com"))
        assert user is not None and user.locked_until is not None
        assert user.failed_login_count == limit
        # Simulate the lock expiring.
        user.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    r = await client.post(
        "/api/v1/auth/login", json={"email": "lock@example.com", "password": TEST_PASSWORD}, headers=headers
    )
    assert r.status_code == 200


async def test_refresh_rotates_and_detects_reuse(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    account = await register_and_login(client, outbox, "rotate@example.com")
    s = get_settings()
    original_refresh = client.cookies.get(s.refresh_cookie_name, path="/api/v1/auth")
    assert original_refresh

    r = await client.post("/api/v1/auth/refresh", headers=account.headers)
    assert r.status_code == 200, r.text
    rotated_refresh = client.cookies.get(s.refresh_cookie_name, path="/api/v1/auth")
    assert rotated_refresh and rotated_refresh != original_refresh
    assert (await client.get("/api/v1/auth/me")).status_code == 200

    # Replaying the old token inside the grace window is reported as superseded, not as theft.
    replay = httpx.AsyncClient(transport=client._transport, base_url="http://testserver")
    replay.cookies.set(s.refresh_cookie_name, original_refresh, path="/api/v1/auth")
    replay_headers = await csrf_headers(replay)
    r = await replay.post("/api/v1/auth/refresh", headers=replay_headers)
    assert r.status_code == 401 and r.json()["code"] == "refresh_superseded"

    # After the grace window, replay revokes the whole family: the legitimate session dies too.
    async with system_session() as session:
        await session.execute(
            update(AuthenticationSession)
            .where(AuthenticationSession.revoked_reason == "rotated")
            .values(revoked_at=datetime.now(UTC) - timedelta(minutes=5))
        )
    r = await replay.post("/api/v1/auth/refresh", headers=replay_headers)
    assert r.status_code == 401 and r.json()["code"] == "session_expired"
    await replay.aclose()

    assert (await client.get("/api/v1/auth/me")).status_code == 401
    assert (await client.post("/api/v1/auth/refresh", headers=account.headers)).status_code == 401
    assert "auth.refresh_reuse_detected" in await _audit_actions()


async def test_refresh_without_cookie(client: httpx.AsyncClient) -> None:
    headers = await csrf_headers(client)
    r = await client.post("/api/v1/auth/refresh", headers=headers)
    assert r.status_code == 401 and r.json()["code"] == "session_expired"


async def test_password_reset_flow(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    await register_and_login(client, outbox, "reset@example.com")
    other_device = await client.get("/api/v1/auth/me")
    assert other_device.status_code == 200

    headers = await csrf_headers(client)
    unknown = await client.post("/api/v1/auth/password/forgot", json={"email": "ghost@example.com"}, headers=headers)
    known = await client.post("/api/v1/auth/password/forgot", json={"email": "reset@example.com"}, headers=headers)
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert len([m for m in outbox.outbox if "reset-password" in m.text_body]) == 1

    token = token_from(outbox, "/reset-password")
    weak = await client.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": "short"}, headers=headers
    )
    assert weak.status_code == 422
    # A failed attempt (validation error) rolls back, so the token is still usable.
    r = await client.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}, headers=headers
    )
    assert r.status_code == 200, r.text
    # Every existing session is revoked.
    assert (await client.get("/api/v1/auth/me")).status_code == 401
    # The token is single-use.
    again = await client.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}, headers=headers
    )
    assert again.status_code == 422

    old = await client.post(
        "/api/v1/auth/login", json={"email": "reset@example.com", "password": TEST_PASSWORD}, headers=headers
    )
    assert old.status_code == 401
    new = await client.post(
        "/api/v1/auth/login", json={"email": "reset@example.com", "password": NEW_PASSWORD}, headers=headers
    )
    assert new.status_code == 200


async def test_change_password_signs_out_other_sessions(make_account, outbox: MemoryEmailSender) -> None:  # type: ignore[no-untyped-def]
    laptop = await make_account("multi@example.com")
    # Second device signs in to the same account.
    from app.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as phone:
        headers = await csrf_headers(phone)
        r = await phone.post(
            "/api/v1/auth/login", json={"email": "multi@example.com", "password": TEST_PASSWORD}, headers=headers
        )
        assert r.status_code == 200
        # The laptop refreshes first, so its current session row is a rotated one; it must survive.
        assert (await laptop.client.post("/api/v1/auth/refresh", headers=laptop.headers)).status_code == 200

        sessions = (await laptop.client.get("/api/v1/account/sessions")).json()
        assert len(sessions) == 2
        assert sum(1 for s in sessions if s["current"]) == 1

        wrong = await laptop.client.put(
            "/api/v1/account/password",
            json={"current_password": "not-my-password-0", "new_password": NEW_PASSWORD},
            headers=laptop.headers,
        )
        assert wrong.status_code == 422
        r = await laptop.client.put(
            "/api/v1/account/password",
            json={"current_password": TEST_PASSWORD, "new_password": NEW_PASSWORD},
            headers=laptop.headers,
        )
        assert r.status_code == 200, r.text
        assert (await laptop.client.get("/api/v1/auth/me")).status_code == 200
        assert (await laptop.client.post("/api/v1/auth/refresh", headers=laptop.headers)).status_code == 200
        assert (await phone.get("/api/v1/auth/me")).status_code == 401
        assert (await phone.post("/api/v1/auth/refresh", headers=headers)).status_code == 401


async def test_revoke_other_session(make_account) -> None:  # type: ignore[no-untyped-def]
    first = await make_account("revoke@example.com")
    from app.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as second:
        headers = await csrf_headers(second)
        await second.post(
            "/api/v1/auth/login", json={"email": "revoke@example.com", "password": TEST_PASSWORD}, headers=headers
        )
        sessions = (await first.client.get("/api/v1/account/sessions")).json()
        other = next(s for s in sessions if not s["current"])
        r = await first.client.delete(f"/api/v1/account/sessions/{other['id']}", headers=first.headers)
        assert r.status_code == 204
        assert (await second.get("/api/v1/auth/me")).status_code == 401
        assert (await first.client.get("/api/v1/auth/me")).status_code == 200


async def test_cannot_revoke_another_users_session(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-s@example.com")
    bob = await make_account("bob-s@example.com")
    bob_session = (await bob.client.get("/api/v1/account/sessions")).json()[0]["id"]
    r = await alice.client.delete(f"/api/v1/account/sessions/{bob_session}", headers=alice.headers)
    assert r.status_code == 404
    assert (await bob.client.get("/api/v1/auth/me")).status_code == 200


async def test_profile_update_and_validation(client: httpx.AsyncClient, outbox: MemoryEmailSender) -> None:
    account = await register_and_login(client, outbox, "profile@example.com")
    r = await client.put(
        "/api/v1/account/profile",
        json={"headline": "Founder", "timezone": "Europe/London", "ai_training_opt_in": True},
        headers=account.headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["headline"] == "Founder" and r.json()["ai_training_opt_in"] is True
    bad_tz = await client.put("/api/v1/account/profile", json={"timezone": "Mars/Base"}, headers=account.headers)
    assert bad_tz.status_code == 422
    unknown_field = await client.put("/api/v1/account/profile", json={"is_admin": True}, headers=account.headers)
    assert unknown_field.status_code == 422
    assert "account.ai_training_preference_changed" in await _audit_actions()


async def test_protected_routes_require_authentication(client: httpx.AsyncClient) -> None:
    for path in ("/api/v1/auth/me", "/api/v1/account/profile", "/api/v1/account/sessions", "/api/v1/jobs"):
        r = await client.get(path)
        assert r.status_code == 401, path
        assert r.headers["content-type"].startswith("application/problem+json")


async def test_forged_access_cookie_is_rejected(client: httpx.AsyncClient) -> None:
    client.cookies.set(get_settings().access_cookie_name, "eyJhbGciOiJub25lIn0.e30.")
    assert (await client.get("/api/v1/auth/me")).status_code == 401
