"""The audit log is append-only. The one exception (account deletion) may only erase the IP address and user agent,
and only inside a transaction that turned on app.audit_redact."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import get_engine


async def _row() -> uuid.UUID:
    row_id = uuid.uuid4()
    async with get_engine().begin() as conn:
        await conn.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))
        await conn.execute(
            text(
                "INSERT INTO audit_logs (id, action, ip, user_agent, metadata) "
                "VALUES (:id, 'test.event', '203.0.113.7', 'test-agent', '{}'::jsonb)"
            ),
            {"id": row_id},
        )
    return row_id


async def _run(sql: str, row_id: uuid.UUID, *, redact: bool) -> None:
    async with get_engine().begin() as conn:
        await conn.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))
        if redact:
            await conn.execute(text("SELECT set_config('app.audit_redact', 'on', true)"))
        await conn.execute(text(sql), {"id": row_id})


@pytest.mark.parametrize(
    ("sql", "redact"),
    [
        ("UPDATE audit_logs SET ip = NULL, user_agent = NULL WHERE id = :id", False),
        ("UPDATE audit_logs SET action = 'other', ip = NULL, user_agent = NULL WHERE id = :id", True),
        ("UPDATE audit_logs SET ip = '198.51.100.1', user_agent = NULL WHERE id = :id", True),
        ("UPDATE audit_logs SET ip = NULL WHERE id = :id", True),
        ("DELETE FROM audit_logs WHERE id = :id", True),
        ("DELETE FROM audit_logs WHERE id = :id", False),
    ],
)
async def test_audit_log_rejects_changes(sql: str, redact: bool) -> None:
    row_id = await _row()
    with pytest.raises(DBAPIError, match="append-only"):
        await _run(sql, row_id, redact=redact)


async def test_redaction_erases_only_ip_and_user_agent() -> None:
    row_id = await _row()
    await _run("UPDATE audit_logs SET ip = NULL, user_agent = NULL WHERE id = :id", row_id, redact=True)
    async with get_engine().begin() as conn:
        await conn.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))
        row = (
            await conn.execute(text("SELECT action, ip, user_agent FROM audit_logs WHERE id = :id"), {"id": row_id})
        ).one()
    assert tuple(row) == ("test.event", None, None)
