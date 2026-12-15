"""Skill Manager API: permissions are enforced server-side, users see only approved knowledge."""

from __future__ import annotations

import pytest

from tests.mastery_support import API, approve_all, item_id, make_admin, seed
from tests.resource_support import run_jobs

ADMIN_ONLY = [
    ("get", "/sources", None),
    ("get", "/publications", None),
    ("get", "/golden-queries", None),
    ("post", "/publish", None),
    ("post", "/retrieval-test", {"query": "hooks"}),
    ("post", "/knowledge/bulk-approve", {"item_ids": ["00000000-0000-0000-0000-000000000000"]}),
    ("post", "/domains", {"slug": "new-domain", "name": "New"}),
]


@pytest.mark.parametrize(("method", "path", "body"), ADMIN_ONLY)
async def test_users_cannot_reach_admin_endpoints(make_account, method: str, path: str, body: object) -> None:  # type: ignore[no-untyped-def]
    user = await make_account("member@example.com")
    kwargs = {"headers": user.headers} | ({"json": body} if body is not None else {})
    r = await getattr(user.client, method)(f"{API}{path}", **kwargs)
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "permission_denied"


async def test_unverified_admin_is_refused(make_account) -> None:  # type: ignore[no-untyped-def]
    from app.scripts.grant_role import run as grant_role

    unverified = await make_account("new-admin@example.com", verify=False)
    assert await grant_role("new-admin@example.com", "admin", revoke=False) == 0
    r = await unverified.client.get(f"{API}/sources")
    assert r.status_code == 403 and r.json()["code"] == "email_not_verified"


async def test_user_sees_only_approved_knowledge_and_active_modes(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    user = await make_account("member@example.com")
    await seed()
    r = await user.client.get(f"{API}/knowledge")
    assert r.status_code == 200 and r.json()["total"] == 0  # everything is still in review
    target = await item_id("business-writing.bluf")
    assert (await user.client.get(f"{API}/knowledge/{target}")).status_code == 404
    admin_view = (await admin.client.get(f"{API}/knowledge", params={"review": "true", "page_size": 200})).json()
    assert admin_view["total"] >= 90 and all(i["pending_review"] for i in admin_view["items"])

    r = await admin.client.post(
        f"{API}/knowledge/bulk-approve", json={"item_ids": [str(target)]}, headers=admin.headers
    )
    assert r.status_code == 200 and r.json()["approved"] == [str(target)]
    listed = (await user.client.get(f"{API}/knowledge")).json()
    assert listed["total"] == 1 and listed["items"][0]["slug"] == "business-writing.bluf"
    detail = (await user.client.get(f"{API}/knowledge/{target}")).json()
    assert detail["current"]["validation_status"] == "approved"
    assert (await user.client.get(f"{API}/knowledge/{target}/versions")).status_code == 403

    modes = (await user.client.get(f"{API}/modes")).json()
    assert len(modes) == 10 and all(m["rubric"]["criteria"] for m in modes)
    domains = (await user.client.get(f"{API}/domains")).json()
    assert len(domains) == 10 and domains[0]["skills"][0]["total_items"] is None
    me = (await user.client.get("/api/v1/auth/me")).json()
    assert me["permissions"] == ["mastery.read"]
    overview = (await user.client.get(f"{API}/overview")).json()
    assert overview["can_write"] is False and overview["can_approve"] is False


async def test_admin_end_to_end_create_review_publish_and_test(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    domains = (await admin.client.get(f"{API}/domains")).json()
    skill = domains[4]["skills"][0]
    body = {
        "skill_id": skill["id"],
        "slug": "business-writing.one-ask",
        "kind": "principle",
        "priority": 4,
        "title": "One ask per message",
        "principle": "Each message should ask the reader for one thing.",
        "explanation": "Several asks compete; the reader answers the easiest and ignores the rest.",
        "application": "If you have three asks, send the most urgent now and queue the others.",
        "examples": ["Could you approve the budget by Thursday?"],
        "applicable_modes": ["founder-communication"],
        "applicable_content_types": ["email"],
    }
    r = await admin.client.post(f"{API}/knowledge", json=body, headers=admin.headers)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["status"] == "draft" and created["latest"]["validation_status"] == "draft"
    r = await admin.client.post(f"{API}/knowledge", json=body, headers=admin.headers)
    assert r.status_code == 409
    bad = body | {"slug": "business-writing.bad-mode", "applicable_modes": ["no-such-mode"]}
    assert (await admin.client.post(f"{API}/knowledge", json=bad, headers=admin.headers)).status_code == 422

    item = created["id"]
    assert (await admin.client.post(f"{API}/knowledge/{item}/submit", headers=admin.headers)).status_code == 200
    r = await admin.client.post(f"{API}/knowledge/{item}/reject", json={"note": "x"}, headers=admin.headers)
    assert r.status_code == 422  # a rejection needs a real note
    r = await admin.client.post(f"{API}/knowledge/{item}/approve", json={"note": "Good"}, headers=admin.headers)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    versions = (await admin.client.get(f"{API}/knowledge/{item}/versions")).json()
    assert [v["validation_status"] for v in versions] == ["approved"]

    r = await admin.client.post(
        f"{API}/golden-queries",
        json={
            "query": "Email asking my manager for one decision",
            "mode_slug": "founder-communication",
            "expected_item_slugs": ["business-writing.one-ask"],
            "k": 8,
        },
        headers=admin.headers,
    )
    assert r.status_code == 201 and r.json()["unknown_slugs"] == []

    r = await admin.client.post(f"{API}/publish", headers=admin.headers)
    assert r.status_code == 202
    assert (await admin.client.post(f"{API}/publish", headers=admin.headers)).status_code == 409
    assert ("mastery.publish", "succeeded") in await run_jobs(limit=5)
    pubs = (await admin.client.get(f"{API}/publications")).json()
    assert pubs[0]["status"] == "active" and pubs[0]["job_status"] == "succeeded"

    r = await admin.client.post(
        f"{API}/retrieval-test",
        json={"query": "email asking for one decision", "mode": "founder-communication", "content_type": "email"},
        headers=admin.headers,
    )
    assert r.status_code == 200, r.text
    test = r.json()
    assert test["publication_status"] == "active" and test["mode_detail"]["slug"] == "founder-communication"
    assert "business-writing.one-ask" in [h["item_slug"] for h in test["hits"]]
    assert all(h["reasons"] for h in test["hits"])
    overview = (await admin.client.get(f"{API}/overview")).json()
    assert overview["active_publication"]["number"] == 1 and overview["can_approve"] is True


async def test_mode_and_rubric_edits_bump_versions(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    mode = (await admin.client.get(f"{API}/modes/educational")).json()
    required = [s["skill_id"] for s in mode["skills"] if s["required"]]
    payload = {
        "name": mode["name"],
        "purpose": mode["purpose"],
        "audience_guidance": mode["audience_guidance"],
        "objectives": mode["objectives"],
        "techniques": mode["techniques"],
        "structures": mode["structures"],
        "editorial_requirements": mode["editorial_requirements"] + ["Cite where a number comes from"],
        "output_format": mode["output_format"],
        "active": True,
        "required_skill_ids": required,
        "optional_skill_ids": [],
    }
    r = await admin.client.put(f"{API}/modes/educational", json=payload, headers=admin.headers)
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2 and len(r.json()["skills"]) == len(required)
    overlap = payload | {"optional_skill_ids": required[:1]}
    assert (await admin.client.put(f"{API}/modes/educational", json=overlap, headers=admin.headers)).status_code == 422
    rubric = mode["rubric"]
    criteria = [{k: c[k] for k in ("key", "name", "description", "guidance", "blocking")} for c in rubric["criteria"]]
    r = await admin.client.put(
        f"{API}/rubrics/{rubric['id']}", json={"name": rubric["name"], "criteria": criteria[:2]}, headers=admin.headers
    )
    assert r.status_code == 200 and r.json()["version"] == 2 and len(r.json()["criteria"]) == 2


async def test_sources_rights_rules(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    r = await admin.client.post(
        f"{API}/sources",
        json={"title": "Style guide", "rights": "cc_by", "rights_evidence": "CC BY 4.0 notice in footer"},
        headers=admin.headers,
    )
    assert r.status_code == 422 and r.json()["code"] == "license_url_required"
    r = await admin.client.post(
        f"{API}/sources",
        json={"title": "Our own handbook", "rights": "owned", "rights_evidence": "Written by our team in 2026"},
        headers=admin.headers,
    )
    assert r.status_code == 201
    source = r.json()["id"]
    assert (await admin.client.delete(f"{API}/sources/{source}", headers=admin.headers)).status_code == 204
