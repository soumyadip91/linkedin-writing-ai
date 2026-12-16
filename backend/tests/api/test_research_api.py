"""Research API: availability, validation, quotas, workspace isolation, save to resources, rerun, cancel, delete."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.db import system_session
from app.domain.storage import get_storage
from app.models import AuditLog, Resource
from app.models.research import ResearchClaim, ResearchSession, ResearchSource
from tests.research_support import API, ResearchEnv, start
from tests.resource_support import run_jobs


async def test_unconfigured_server_reports_unavailable_and_refuses_runs(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-unconf@example.com")
    status = (await alice.client.get(f"{API}/research/status", headers=alice.headers)).json()
    assert status["available"] is False
    assert status["search_configured"] is False
    assert any("TAVILY_API_KEY" in m for m in status["missing"])
    r = await alice.client.post(f"{API}/research", json={"topic": "B2B content"}, headers=alice.headers)
    assert r.status_code == 503
    assert r.json()["code"] == "research_unavailable"


async def test_status_lists_depths_and_usage(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-status@example.com")
    await start(alice)
    status = (await alice.client.get(f"{API}/research/status", headers=alice.headers)).json()
    assert status["available"] is True
    assert [d["value"] for d in status["depths"]] == ["quick", "standard", "deep"]
    assert status["runs_this_month"] == 1
    assert status["active_runs"] == 1


async def test_validation_and_unverified_email(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-valid@example.com")
    for body in (
        {"topic": "ab"},
        {"topic": "Valid topic", "depth": "extreme"},
        {"topic": "Valid topic", "questions": ["q"] * 6},
        {"topic": "Valid topic", "recency_days": 0},
    ):
        r = await alice.client.post(f"{API}/research", json=body, headers=alice.headers)
        assert r.status_code == 422, body
    bob = await make_account("bob-unverified@example.com", verify=False)
    r = await bob.client.post(f"{API}/research", json={"topic": "Valid topic"}, headers=bob.headers)
    assert r.status_code == 403


async def test_active_and_monthly_quotas(
    make_account, research_env: ResearchEnv, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-quota@example.com")
    monkeypatch.setattr(get_settings(), "research_max_active_runs", 1)
    await start(alice)
    r = await alice.client.post(f"{API}/research", json={"topic": "Another topic"}, headers=alice.headers)
    assert r.status_code == 409
    assert r.json()["code"] == "research_active_limit"
    await run_jobs()
    monkeypatch.setattr(get_settings(), "research_max_runs_per_month", 1)
    r = await alice.client.post(f"{API}/research", json={"topic": "Another topic"}, headers=alice.headers)
    assert r.status_code == 429


async def test_other_workspaces_cannot_see_or_touch_a_session(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-iso@example.com")
    mallory = await make_account("mallory-iso@example.com")
    created = await start(alice)
    await run_jobs()
    sid = created["id"]
    async with system_session() as db:
        source_id = await db.scalar(select(ResearchSource.id).where(ResearchSource.fetch_status == "fetched"))
    for method, path in (
        ("get", f"/research/{sid}"),
        ("get", f"/research/{sid}/sources"),
        ("get", f"/research/{sid}/claims"),
        ("post", f"/research/{sid}/rerun"),
        ("post", f"/research/{sid}/cancel"),
        ("post", f"/research/{sid}/sources/{source_id}/save"),
        ("delete", f"/research/{sid}"),
    ):
        kwargs = {"json": {}} if method == "post" else {}
        r = await getattr(mallory.client, method)(f"{API}{path}", headers=mallory.headers, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code)
    assert (await mallory.client.get(f"{API}/research", headers=mallory.headers)).json() == []
    assert len((await alice.client.get(f"{API}/research", headers=alice.headers)).json()) == 1


async def test_claim_filters(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-filter@example.com")
    created = await start(alice)
    await run_jobs()
    r = await alice.client.get(f"{API}/research/{created['id']}/claims?status=unverified", headers=alice.headers)
    assert r.status_code == 200
    assert r.json() and all(c["status"] == "unverified" for c in r.json())
    r = await alice.client.get(f"{API}/research/{created['id']}/claims?type=statistic", headers=alice.headers)
    assert all(c["claim_type"] == "statistic" for c in r.json())
    r = await alice.client.get(f"{API}/research/{created['id']}/claims?status=true", headers=alice.headers)
    assert r.status_code == 422


async def test_save_source_to_resources_copies_the_snapshot(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-save@example.com")
    created = await start(alice)
    await run_jobs()
    sources = (await alice.client.get(f"{API}/research/{created['id']}/sources", headers=alice.headers)).json()
    fetched = next(s for s in sources if s["url"] == "https://www.bls.gov/report")
    failed = next(s for s in sources if s["fetch_status"] == "failed")

    r = await alice.client.post(
        f"{API}/research/{created['id']}/sources/{failed['id']}/save", json={}, headers=alice.headers
    )
    assert r.status_code == 409
    r = await alice.client.post(
        f"{API}/research/{created['id']}/sources/{fetched['id']}/save", json={}, headers=alice.headers
    )
    assert r.status_code == 201, r.text
    resource_id = r.json()["resource_id"]
    again = await alice.client.post(
        f"{API}/research/{created['id']}/sources/{fetched['id']}/save", json={}, headers=alice.headers
    )
    assert again.status_code == 409

    resource = (await alice.client.get(f"{API}/resources/{resource_id}", headers=alice.headers)).json()
    assert resource["usage_classifications"] == ["research_reference"]
    async with system_session() as db:
        row = await db.get(Resource, uuid.UUID(resource_id))
        source = await db.get(ResearchSource, uuid.UUID(fetched["id"]))
        assert row is not None and row.url is not None and source is not None
        assert row.url.snapshot_key != source.snapshot_key  # independent copy
        assert row.url.original_url == "https://www.bls.gov/report"
        assert source.saved_resource_id == row.id
        audit = await db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action == "research.source_saved")
        )
        assert audit == 1
    listed = (await alice.client.get(f"{API}/research/{created['id']}/sources", headers=alice.headers)).json()
    assert next(s for s in listed if s["id"] == fetched["id"])["saved_resource_id"] == resource_id


async def test_rerun_creates_a_linked_session(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-rerun@example.com")
    created = await start(alice, questions=["Q one?"], recency_days=365)
    await run_jobs()
    r = await alice.client.post(f"{API}/research/{created['id']}/rerun", headers=alice.headers)
    assert r.status_code == 202
    rerun = r.json()
    assert rerun["rerun_of_id"] == created["id"]
    assert rerun["focus_questions"] == ["Q one?"]
    assert rerun["recency_days"] == 365
    await run_jobs()
    detail = (await alice.client.get(f"{API}/research/{rerun['id']}", headers=alice.headers)).json()
    assert detail["status"] == "completed"


async def test_cancel_before_start(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-cancel@example.com")
    created = await start(alice)
    r = await alice.client.post(f"{API}/research/{created['id']}/cancel", headers=alice.headers)
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"
    assert await run_jobs() == []  # the job was cancelled before it ran
    r = await alice.client.post(f"{API}/research/{created['id']}/cancel", headers=alice.headers)
    assert r.status_code == 409


async def test_delete_removes_rows_and_stored_objects(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-delete@example.com")
    created = await start(alice)
    r = await alice.client.delete(f"{API}/research/{created['id']}", headers=alice.headers)
    assert r.status_code == 409  # still queued: cancel first
    await run_jobs()
    async with system_session() as db:
        keys = [
            k
            for pair in (await db.execute(select(ResearchSource.snapshot_key, ResearchSource.text_key))).all()
            for k in pair
            if k
        ]
    assert keys
    r = await alice.client.delete(f"{API}/research/{created['id']}", headers=alice.headers)
    assert r.status_code == 204
    async with system_session() as db:
        assert await db.scalar(select(func.count()).select_from(ResearchSession)) == 0
        assert await db.scalar(select(func.count()).select_from(ResearchSource)) == 0
        assert await db.scalar(select(func.count()).select_from(ResearchClaim)) == 0
    storage = get_storage()
    for key in keys:
        with pytest.raises(Exception):  # noqa: B017, PT011 - any "missing object" error proves deletion
            await storage.get(key)
