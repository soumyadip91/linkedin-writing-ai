"""Test configuration.

Tests run against a real PostgreSQL database (`writing_ai_test`) and Redis (db 15). The database role
must not be a superuser, otherwise Row-Level Security would be bypassed and isolation tests would be
meaningless (a test asserts this).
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
        "FRONTEND_URL": "http://localhost:3000",
        "CORS_ORIGINS": "http://localhost:3000",
        "STORAGE_BACKEND": "local",
        "STORAGE_LOCAL_DIR": "/tmp/writing-ai-test-objects",
    }
)
# Tests never reach paid providers: provider doubles are installed explicitly where needed.
os.environ.pop("VOYAGE_API_KEY", None)
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://writing_ai:writing_ai@127.0.0.1:5432/writing_ai_test")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/15")

import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.redis import get_redis
from app.domain.email.sender import MemoryEmailSender, get_email_sender
from tests.dna_support import writer  # noqa: F401 - shared fixture for Writing DNA tests
from tests.generation_support import gen_env  # noqa: F401 - shared fixture for generation tests
from tests.research_support import research_env  # noqa: F401 - shared fixture for Research tests

BACKEND = Path(__file__).resolve().parents[1]
KEEP_TABLES = {"alembic_version", "roles", "permissions", "role_permissions"}
TEST_PASSWORD = "correct-horse-battery-staple-42"


def _alembic_config() -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    return cfg


SYSTEM_ROWS: list[dict[str, object]] = []


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    cfg = _alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


async def _restore_system_rows(conn: object) -> None:
    """TRUNCATE ... CASCADE also empties tables that reference workspaces, including the system categories
    seeded by migrations; put them back so every test starts from the migrated state."""
    if not SYSTEM_ROWS:
        return
    await conn.execute(  # type: ignore[attr-defined]
        text("SELECT set_config('app.rls_bypass', 'on', true)")
    )
    await conn.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO resource_categories (id, workspace_id, name, slug, is_system, created_at, updated_at) "
            "VALUES (:id, NULL, :name, :slug, true, now(), now()) ON CONFLICT DO NOTHING"
        ),
        SYSTEM_ROWS,
    )


@pytest.fixture(autouse=True)
async def clean_state(migrated_database: None) -> AsyncIterator[None]:
    if not SYSTEM_ROWS:
        async with get_engine().begin() as conn:
            await conn.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))
            rows = await conn.execute(
                text("SELECT id, name, slug FROM resource_categories WHERE workspace_id IS NULL AND is_system")
            )
            SYSTEM_ROWS.extend({"id": r.id, "name": r.name, "slug": r.slug} for r in rows)
    yield
    async with get_engine().begin() as conn:
        rows = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        tables = [r[0] for r in rows if r[0] not in KEEP_TABLES]
        if tables:
            await conn.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))
        await _restore_system_rows(conn)
    await get_redis().flushdb()
    outbox = get_email_sender()
    assert isinstance(outbox, MemoryEmailSender)
    outbox.outbox.clear()


@pytest.fixture
def outbox() -> MemoryEmailSender:
    sender = get_email_sender()
    assert isinstance(sender, MemoryEmailSender)
    return sender


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


async def csrf_headers(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.get("/api/v1/auth/csrf")
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def token_from(outbox: MemoryEmailSender, path: str) -> str:
    for message in reversed(outbox.outbox):
        match = re.search(rf"{re.escape(path)}\?token=([A-Za-z0-9_\-%]+)", message.text_body)
        if match:
            return match.group(1)
    raise AssertionError(f"No email containing {path}")


@dataclass
class Account:
    client: httpx.AsyncClient
    email: str
    password: str
    headers: dict[str, str]
    user_id: uuid.UUID
    workspace_id: uuid.UUID


async def register_and_login(
    client: httpx.AsyncClient, outbox: MemoryEmailSender, email: str, *, verify: bool = True
) -> Account:
    headers = await csrf_headers(client)
    r = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": TEST_PASSWORD, "display_name": email.split("@")[0]},
        headers=headers,
    )
    assert r.status_code == 202, r.text
    if verify:
        r = await client.post(
            "/api/v1/auth/verify-email", json={"token": token_from(outbox, "/verify-email")}, headers=headers
        )
        assert r.status_code == 200, r.text
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": TEST_PASSWORD}, headers=headers)
    assert r.status_code == 200, r.text
    me = (await client.get("/api/v1/auth/me")).json()
    return Account(client, email, TEST_PASSWORD, headers, uuid.UUID(me["id"]), uuid.UUID(me["workspace"]["id"]))


@pytest.fixture
async def make_account(outbox: MemoryEmailSender) -> AsyncIterator[object]:
    from app.main import app

    clients: list[httpx.AsyncClient] = []

    async def factory(email: str, verify: bool = True) -> Account:
        c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")
        clients.append(c)
        return await register_and_login(c, outbox, email, verify=verify)

    yield factory
    for c in clients:
        await c.aclose()


__all__ = ["TEST_PASSWORD", "Account", "csrf_headers", "get_settings", "register_and_login", "token_from"]
