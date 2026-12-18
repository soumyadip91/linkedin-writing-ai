"""Workflow H (account and data rights): writing defaults, usage, dashboard, the unified Library, full data export
and account deletion with purge. Every check runs against the real database with Row-Level Security on."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from sqlalchemy import select, text

from app.core.db import get_engine, system_session
from app.domain.account_data import deletion as deletion_mod
from app.domain.account_data import export as export_mod
from app.domain.account_data.export import workspace_tables
from app.domain.jobs.service import create_job
from app.domain.storage import StorageError, get_storage
from app.models import AuditLog, DataExport, ResourceFile, User
from tests.dna_support import paste
from tests.generation_support import API, GenerationEnv, generate
from tests.mastery_support import seed
from tests.resource_support import make_pdf, run_jobs


async def _draft(account) -> dict:  # type: ignore[no-untyped-def]
    started = await generate(account, mode="analytical", max_refinement_cycles=0)
    assert ("generation.run", "succeeded") in await run_jobs(limit=5)
    run = (await account.client.get(f"{API}/content/runs/{started['run']['id']}")).json()
    return (await account.client.get(f"{API}/content/{run['draft_id']}")).json()


async def _upload(account, name: str = "notes.pdf") -> dict:  # type: ignore[no-untyped-def]
    r = await account.client.post(
        f"{API}/resources/upload",
        files={"file": (name, make_pdf(["Buyers trust people more than brands. " * 20]))},
        headers=account.headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------------------------- defaults


async def test_writing_defaults_are_saved_validated_and_returned_by_me(make_account) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("defaults-alice@example.com")
    body = {"default_content_type": "newsletter", "default_mode": "analytical", "default_audience": "  CFOs  "}
    r = await alice.client.put(f"{API}/account/profile", json=body, headers=alice.headers)
    assert r.status_code == 200, r.text
    assert r.json()["default_audience"] == "CFOs"
    me = (await alice.client.get(f"{API}/auth/me")).json()["profile"]
    assert (me["default_content_type"], me["default_mode"], me["default_audience"]) == (
        "newsletter",
        "analytical",
        "CFOs",
    )

    bad_mode = await alice.client.put(f"{API}/account/profile", json={"default_mode": "nope"}, headers=alice.headers)
    assert bad_mode.status_code == 422 and bad_mode.json()["code"] == "invalid_mode"
    bad_type = await alice.client.put(
        f"{API}/account/profile", json={"default_content_type": "tweet"}, headers=alice.headers
    )
    assert bad_type.status_code == 422

    cleared = await alice.client.put(
        f"{API}/account/profile", json={"default_mode": None, "default_audience": ""}, headers=alice.headers
    )
    assert cleared.json()["default_mode"] is None and cleared.json()["default_audience"] is None
    assert cleared.json()["default_content_type"] == "newsletter"


# --------------------------------------------------------------------------------- usage, library, dashboard


async def test_usage_counts_this_months_work_against_limits(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("usage-alice@example.com")
    bob = await make_account("usage-bob@example.com")
    fresh = (await alice.client.get(f"{API}/account/usage")).json()
    assert fresh["generations"]["used"] == 0 and fresh["generations"]["limit"] > 0
    assert fresh["storage_bytes"] == {"used": 0, "limit": fresh["storage_bytes"]["limit"]}

    await _draft(alice)
    await _upload(alice)
    used = (await alice.client.get(f"{API}/account/usage")).json()
    assert used["generations"]["used"] == 1
    assert used["resources"]["used"] == 1 and used["storage_bytes"]["used"] > 0
    assert used["ai_calls"] >= 1 and used["ai_cost_usd"] >= 0
    assert (await bob.client.get(f"{API}/account/usage")).json()["generations"]["used"] == 0


async def test_library_lists_filters_searches_and_isolates_workspaces(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("library-alice@example.com")
    bob = await make_account("library-bob@example.com")
    draft = await _draft(alice)
    r = await alice.client.post(
        f"{API}/content/projects",
        json={
            "title": "Q1 thought leadership",
            "content_type": "linkedin_post",
            "description": "Series on 100% pricing",
        },
        headers=alice.headers,
    )
    assert r.status_code == 201, r.text

    page = (await alice.client.get(f"{API}/library")).json()
    assert page["total"] == 2
    assert {i["type"] for i in page["items"]} == {"draft", "project"}
    assert page["items"][0]["type"] == "project"  # newest activity first
    item = next(i for i in page["items"] if i["type"] == "draft")
    assert item["id"] == draft["id"] and item["excerpt"]

    only_projects = (await alice.client.get(f"{API}/library", params={"type": "project"})).json()
    assert [i["title"] for i in only_projects["items"]] == ["Q1 thought leadership"]
    # Wildcards in the search are literal text, not patterns.
    assert (await alice.client.get(f"{API}/library", params={"q": "100%"})).json()["total"] == 1
    assert (await alice.client.get(f"{API}/library", params={"q": "1_0"})).json()["total"] == 0
    assert (await alice.client.get(f"{API}/library", params={"status": "final"})).json()["total"] == 0
    paged = (await alice.client.get(f"{API}/library", params={"limit": 1, "offset": 1})).json()
    assert len(paged["items"]) == 1 and paged["total"] == 2

    assert (await bob.client.get(f"{API}/library")).json()["total"] == 0
    assert (await bob.client.delete(f"{API}/content/{draft['id']}", headers=bob.headers)).status_code == 404
    assert (await alice.client.delete(f"{API}/content/{draft['id']}", headers=alice.headers)).status_code == 204
    assert (await alice.client.get(f"{API}/library", params={"type": "draft"})).json()["total"] == 0


async def test_dashboard_tracks_onboarding(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("dash-alice@example.com")
    first = (await alice.client.get(f"{API}/dashboard")).json()
    steps = {s["key"]: s["done"] for s in first["onboarding"]}
    assert steps == {
        "verify_email": True,
        "add_samples": False,
        "build_dna": False,
        "add_resource": False,
        "first_draft": False,
    }
    assert first["onboarding_complete"] is False
    assert first["dna"]["status"] == "insufficient" and first["dna"]["samples"] == 0
    assert first["recent_drafts"] == [] and first["usage"]["generations"]["used"] == 0

    for i in range(3):
        await paste(alice, f"Sample {i}. I write short posts about sales and trust. " * 8, content_type="linkedin_post")
    await _draft(alice)
    after = (await alice.client.get(f"{API}/dashboard")).json()
    steps = {s["key"]: s["done"] for s in after["onboarding"]}
    assert steps["add_samples"] and steps["first_draft"] and not steps["build_dna"]
    assert after["dna"]["samples"] == 3 and len(after["recent_drafts"]) == 1


# ------------------------------------------------------------------------------------------------ export


async def test_export_builds_a_complete_zip_only_its_owner_can_download(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("export-alice@example.com")
    bob = await make_account("export-bob@example.com")
    draft = await _draft(alice)
    # Same title, created moments later: the time-ordered ids share a prefix, so export paths use the full id.
    second = await _draft(alice)
    await _upload(alice, "playbook.pdf")
    await paste(alice, "My own sample about pricing conversations with buyers. " * 6, content_type="linkedin_post")
    await run_jobs(limit=20)
    bob_draft = await _draft(bob)

    r = await alice.client.post(f"{API}/account/exports", headers=alice.headers)
    assert r.status_code == 202, r.text
    export = r.json()
    assert export["status"] == "queued"
    again = await alice.client.post(f"{API}/account/exports", headers=alice.headers)
    assert again.status_code == 409 and again.json()["code"] == "export_in_progress"
    early = await alice.client.get(f"{API}/account/exports/{export['id']}/download")
    assert early.status_code == 409

    assert (export_mod.ACCOUNT_EXPORT, "succeeded") in await run_jobs(limit=5)
    listed = (await alice.client.get(f"{API}/account/exports")).json()
    assert listed[0]["status"] == "ready" and listed[0]["size_bytes"] > 0 and listed[0]["expires_at"]
    assert (await bob.client.get(f"{API}/account/exports")).json() == []
    assert (await bob.client.get(f"{API}/account/exports/{export['id']}/download")).status_code == 404

    r = await alice.client.get(f"{API}/account/exports/{export['id']}/download")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    all_names = zf.namelist()
    assert len(all_names) == len(set(all_names)), "the archive must not contain the same name twice"
    names = set(all_names)
    assert len({n.split("/")[1] for n in names if n.startswith("drafts/")}) == 2
    assert {"README.md", "account.json", "data/generated_drafts.jsonl", "data/draft_versions.jsonl"} <= names
    assert any(n.startswith("drafts/") and n.endswith("v001.md") for n in names)
    assert any(n.startswith("writing-samples/") for n in names)
    assert any(n.startswith("resources/files/") and n.endswith("playbook.pdf") for n in names)
    assert any(n.startswith("resources/text/") for n in names)
    account = json.loads(zf.read("account.json"))
    assert account["user"]["email"] == alice.email
    assert "password_hash" not in zf.read("account.json").decode()

    drafts = [json.loads(line) for line in zf.read("data/generated_drafts.jsonl").decode().splitlines()]
    assert sorted(d["id"] for d in drafts) == sorted([draft["id"], second["id"]])
    everything = b"".join(zf.read(n) for n in names)
    assert bob_draft["id"].encode() not in everything  # nothing from another workspace
    assert b"refresh_token_hash" not in everything

    # The export file is removed once it expires.
    async with system_session() as session:
        row = await session.get(DataExport, export["id"])
        assert row is not None
        key = row.storage_key
        row.expires_at = row.created_at
    async with system_session() as session:
        await create_job(
            session, job_type=export_mod.EXPIRE_EXPORTS, queue="maintenance", workspace_id=None, created_by=None
        )
    assert (export_mod.EXPIRE_EXPORTS, "succeeded") in await run_jobs(limit=3)
    assert (await alice.client.get(f"{API}/account/exports/{export['id']}/download")).status_code == 409
    assert key is not None
    with pytest.raises(StorageError):
        await get_storage().get(key)


async def test_export_requires_a_verified_email(make_account) -> None:  # type: ignore[no-untyped-def]
    carol = await make_account("export-carol@example.com", verify=False)
    r = await carol.client.post(f"{API}/account/exports", headers=carol.headers)
    assert r.status_code == 403 and r.json()["code"] == "email_not_verified"


# ---------------------------------------------------------------------------------------------- deletion


async def test_account_deletion_signs_out_and_purges_every_record_and_file(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("delete-alice@example.com")
    bob = await make_account("delete-bob@example.com")
    await _draft(alice)
    await _upload(alice)
    await run_jobs(limit=20)
    await _draft(bob)
    async with system_session() as session:
        keys = list(
            await session.scalars(
                select(ResourceFile.storage_key).where(ResourceFile.workspace_id == alice.workspace_id)
            )
        )
    assert keys

    wrong = await alice.client.request(
        "DELETE", f"{API}/account", json={"password": "not-my-password", "confirm": "DELETE"}, headers=alice.headers
    )
    assert wrong.status_code == 422 and wrong.json()["code"] == "invalid_password"
    unconfirmed = await alice.client.request(
        "DELETE", f"{API}/account", json={"password": alice.password, "confirm": "yes"}, headers=alice.headers
    )
    assert unconfirmed.status_code == 422
    assert (await alice.client.get(f"{API}/auth/me")).status_code == 200

    r = await alice.client.request(
        "DELETE", f"{API}/account", json={"password": alice.password, "confirm": "DELETE"}, headers=alice.headers
    )
    assert r.status_code == 202, r.text
    assert "access" in r.headers.get("set-cookie", "").lower() or "max-age=0" in r.headers.get("set-cookie", "").lower()
    assert (await alice.client.get(f"{API}/auth/me")).status_code == 401
    login = await alice.client.post(
        f"{API}/auth/login", json={"email": alice.email, "password": alice.password}, headers=alice.headers
    )
    assert login.status_code in (401, 403, 423)

    assert (deletion_mod.ACCOUNT_PURGE, "succeeded") in await run_jobs(limit=5)

    async with get_engine().begin() as conn:
        await conn.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))
        for table in workspace_tables():
            if table.name == "audit_logs":  # kept as the security trail, with IP and user agent erased (below)
                continue
            count = await conn.scalar(
                text(f"SELECT count(*) FROM {table.name} WHERE workspace_id = :ws"), {"ws": alice.workspace_id}
            )
            assert count == 0, f"{table.name} still has rows for the deleted workspace"
        assert (
            await conn.scalar(text("SELECT count(*) FROM workspaces WHERE id = :ws"), {"ws": alice.workspace_id}) == 0
        )
    async with system_session() as session:
        assert await session.get(User, alice.user_id) is None
        trail = list(await session.scalars(select(AuditLog).where(AuditLog.actor_user_id == alice.user_id)))
        assert {"account.deletion_requested", "account.deleted"} <= {a.action for a in trail}
        assert all(a.ip is None and a.user_agent is None for a in trail)
        assert await session.get(User, bob.user_id) is not None
    for key in keys:
        with pytest.raises(StorageError):
            await get_storage().get(key)
    # Another workspace is untouched.
    assert (await bob.client.get(f"{API}/library")).json()["total"] == 1
