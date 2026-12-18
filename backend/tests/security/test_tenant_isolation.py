"""Tenant isolation: database-level RLS coverage and behaviour, plus API-level ownership checks.

These tests are the guard rail for every later phase: any new table with a workspace_id column must
either get an RLS policy or be added to RLS_EXEMPT with a written justification.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.db import get_engine, system_session, workspace_session
from app.domain.jobs import service as jobs

# Tables that carry workspace_id but are deliberately not under RLS, with the reason.
RLS_EXEMPT = {
    # Read only by the auth service in system sessions to resolve membership; it is the source of the
    # workspace context itself, so it cannot be filtered by that context.
    "workspace_members": "membership lookup that establishes the workspace context",
    # Read only by the auth service (system session) keyed by refresh-token hash or session id.
    "authentication_sessions": "auth bookkeeping, accessed only through system sessions by user id",
}


async def test_application_role_cannot_bypass_rls() -> None:
    async with get_engine().connect() as conn:
        row = (
            await conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"))
        ).one()
    assert row == (False, False), "Tests must run as a non-superuser role or RLS tests prove nothing"


async def test_every_workspace_table_has_forced_rls() -> None:
    async with get_engine().connect() as conn:
        tables = set(
            (
                await conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND column_name = 'workspace_id'"
                    )
                )
            ).scalars()
        )
        protected = {
            r.relname: (r.relrowsecurity, r.relforcerowsecurity)
            for r in await conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r'"
                )
            )
        }
        policies = set(
            (await conn.execute(text("SELECT tablename FROM pg_policies WHERE schemaname = 'public'"))).scalars()
        )
    missing = []
    for table in sorted(tables - set(RLS_EXEMPT)):
        if protected.get(table) != (True, True) or table not in policies:
            missing.append(table)
    assert not missing, f"Tables with workspace_id but without forced RLS + policy: {missing}"


async def _two_workspaces_with_jobs() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    # Workspaces need owners; build them through raw SQL in a system session to keep this test independent
    # of the account service.
    async with system_session() as s:
        ids = []
        for name in ("a", "b"):
            user_id, ws_id = uuid.uuid4(), uuid.uuid4()
            await s.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, status, failed_login_count, created_at, updated_at) "
                    "VALUES (:id, :email, 'x', 'active', 0, now(), now())"
                ),
                {"id": user_id, "email": f"{name}-{user_id.hex[:6]}@example.com"},
            )
            await s.execute(
                text(
                    "INSERT INTO workspaces (id, name, kind, plan, owner_user_id, created_at, updated_at) "
                    "VALUES (:id, :name, 'personal', 'free', :owner, now(), now())"
                ),
                {"id": ws_id, "name": name, "owner": user_id},
            )
            job = await jobs.create_job(
                s, job_type="test.noop", queue="maintenance", workspace_id=ws_id, created_by=user_id
            )
            ids.append((ws_id, job.id))
    (ws_a, job_a), (ws_b, job_b) = ids
    return ws_a, job_a, ws_b, job_b


async def test_rls_hides_and_protects_other_workspace_rows() -> None:
    ws_a, job_a, ws_b, job_b = await _two_workspaces_with_jobs()

    async with workspace_session(ws_a) as s:
        visible = set((await s.execute(text("SELECT id FROM background_jobs"))).scalars())
        assert visible == {job_a}
        # Updates and deletes silently affect nothing outside the workspace.
        updated = await s.execute(text("UPDATE background_jobs SET message = 'x' WHERE id = :id"), {"id": job_b})
        assert updated.rowcount == 0  # type: ignore[attr-defined]
        deleted = await s.execute(text("DELETE FROM background_jobs WHERE id = :id"), {"id": job_b})
        assert deleted.rowcount == 0  # type: ignore[attr-defined]

    # Inserting a row for another workspace violates the policy's WITH CHECK.
    with pytest.raises(DBAPIError):
        async with workspace_session(ws_a) as s:
            await s.execute(
                text(
                    "INSERT INTO background_jobs (id, type, queue, status, workspace_id, payload, attempts, "
                    "max_attempts, progress_pct, cancel_requested, dead_lettered, created_at, updated_at) VALUES "
                    "(:id, 't', 'maintenance', 'pending', :ws, '{}', 0, 1, 0, false, false, now(), now())"
                ),
                {"id": uuid.uuid4(), "ws": ws_b},
            )


async def test_no_context_means_no_rows() -> None:
    await _two_workspaces_with_jobs()
    async with get_engine().connect() as conn:
        count = (await conn.execute(text("SELECT count(*) FROM background_jobs"))).scalar()
    assert count == 0


async def test_audit_log_is_append_only() -> None:
    async with system_session() as s:
        await s.execute(
            text("INSERT INTO audit_logs (id, action, created_at, metadata) VALUES (:id, 'test.event', now(), '{}')"),
            {"id": uuid.uuid4()},
        )
    with pytest.raises(DBAPIError):
        async with system_session() as s:
            await s.execute(text("UPDATE audit_logs SET action = 'tampered'"))
    with pytest.raises(DBAPIError):
        async with system_session() as s:
            await s.execute(text("DELETE FROM audit_logs"))


async def test_api_cannot_read_or_cancel_another_users_job(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-j@example.com")
    bob = await make_account("bob-j@example.com")
    async with system_session() as s:
        job = await jobs.create_job(
            s, job_type="test.noop", queue="maintenance", workspace_id=bob.workspace_id, created_by=bob.user_id
        )
        job_id = job.id

    assert (await bob.client.get(f"/api/v1/jobs/{job_id}")).status_code == 200
    assert [j["id"] for j in (await bob.client.get("/api/v1/jobs")).json()] == [str(job_id)]

    assert (await alice.client.get(f"/api/v1/jobs/{job_id}")).status_code == 404
    assert (await alice.client.get("/api/v1/jobs")).json() == []
    assert (await alice.client.post(f"/api/v1/jobs/{job_id}/cancel", headers=alice.headers)).status_code == 404
    assert (await alice.client.get(f"/api/v1/jobs/{job_id}/events")).status_code == 404

    status = (await bob.client.get(f"/api/v1/jobs/{job_id}")).json()["status"]
    assert status == "pending"
