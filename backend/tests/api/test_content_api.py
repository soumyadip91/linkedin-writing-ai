"""Content API: availability, projects, validation, quotas, versions, restore, export and project-scoped resources."""

from __future__ import annotations

import pytest

from app.ai import registry
from app.core.config import get_settings
from tests.generation_support import API, GenerationEnv, generate
from tests.mastery_support import seed
from tests.resource_support import run_jobs


async def test_generation_is_unavailable_without_a_model_key(make_account, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(registry, "_providers", {})
    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    await seed()
    alice = await make_account("content-off@example.com")
    status = (await alice.client.get(f"{API}/content/status")).json()
    assert status["available"] is False and status["missing"] == ["text generation (ANTHROPIC_API_KEY)"]
    r = await alice.client.post(
        f"{API}/content/generate",
        json={"topic": "Pricing lessons", "content_type": "linkedin_post"},
        headers=alice.headers,
    )
    assert r.status_code == 503 and r.json()["code"] == "generation_unavailable"
    # Mode recommendation still works, from keyword cues, and says so.
    r = await alice.client.post(
        f"{API}/content/recommend-mode", json={"topic": "How to run better one-on-ones"}, headers=alice.headers
    )
    assert r.status_code == 200 and r.json()["mode"] == "educational" and r.json()["source"] == "heuristic"


async def test_recommend_mode_uses_the_fast_model(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("content-recommend@example.com")
    gen_env.writer.suggested_mode = "storytelling"
    r = await alice.client.post(
        f"{API}/content/recommend-mode", json={"topic": "The day our biggest customer churned"}, headers=alice.headers
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "mode": "storytelling",
        "name": "Storytelling",
        "rationale": "The piece interprets evidence about buyer behaviour.",
        "source": "ai",
        "research_need": "helpful",
    }


async def test_projects_crud_and_isolation(make_account) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("content-projects-a@example.com")
    bob = await make_account("content-projects-b@example.com")
    r = await alice.client.post(
        f"{API}/content/projects",
        json={"title": "Q1 founder series", "mode": "founder-communication", "audience": "Seed investors"},
        headers=alice.headers,
    )
    assert r.status_code == 201, r.text
    project = r.json()
    assert project["mode"] == "founder-communication" and project["audience"] == "Seed investors"
    bad = await alice.client.post(
        f"{API}/content/projects", json={"title": "X", "mode": "not-a-mode"}, headers=alice.headers
    )
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_mode"

    r = await alice.client.patch(
        f"{API}/content/projects/{project['id']}", json={"title": "Founder series", "mode": None}, headers=alice.headers
    )
    assert r.json()["title"] == "Founder series" and r.json()["mode"] is None
    assert (await bob.client.get(f"{API}/content/projects/{project['id']}")).status_code == 404
    assert (
        await bob.client.patch(f"{API}/content/projects/{project['id']}", json={"title": "x"}, headers=bob.headers)
    ).status_code == 404
    assert (await bob.client.get(f"{API}/content/projects")).json() == []
    assert (
        await alice.client.delete(f"{API}/content/projects/{project['id']}", headers=alice.headers)
    ).status_code == 204
    assert (await alice.client.get(f"{API}/content/projects")).json() == []


async def test_generate_validation(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("content-validate-a@example.com")
    bob = await make_account("content-validate-b@example.com")
    r = await alice.client.post(
        f"{API}/content/generate", json={"topic": "Pricing", "mode": "nope"}, headers=alice.headers
    )
    assert r.status_code == 422 and r.json()["code"] == "invalid_mode"
    r = await alice.client.post(
        f"{API}/content/generate", json={"topic": "Pricing", "content_type": "tweet"}, headers=alice.headers
    )
    assert r.status_code == 422
    # Another workspace's research session and project are not found.
    research = await bob.client.post(
        f"{API}/research", json={"topic": "LinkedIn content and B2B buying"}, headers=bob.headers
    )
    project = await bob.client.post(f"{API}/content/projects", json={"title": "Bob's"}, headers=bob.headers)
    r = await alice.client.post(
        f"{API}/content/generate",
        json={"topic": "Pricing", "research": {"session_id": research.json()["id"]}},
        headers=alice.headers,
    )
    assert r.status_code == 422 and r.json()["code"] == "research_not_found"
    r = await alice.client.post(
        f"{API}/content/generate", json={"topic": "Pricing", "project_id": project.json()["id"]}, headers=alice.headers
    )
    assert r.status_code == 404 and r.json()["code"] == "project_not_found"
    # Bob's own research has not run yet, so it cannot be used.
    r = await bob.client.post(
        f"{API}/content/generate",
        json={"topic": "Pricing", "research": {"session_id": research.json()["id"]}},
        headers=bob.headers,
    )
    assert r.status_code == 422 and r.json()["code"] == "research_not_completed"


async def test_quotas(make_account, gen_env: GenerationEnv, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    await seed()
    s = get_settings()
    monkeypatch.setattr(s, "generation_max_active_runs", 1)
    alice = await make_account("content-quota@example.com")
    first = await generate(alice)
    assert first["quota_remaining"] == s.generation_max_runs_per_month - 1
    r = await alice.client.post(f"{API}/content/generate", json={"topic": "Second topic"}, headers=alice.headers)
    assert r.status_code == 409 and r.json()["code"] == "generation_active_limit"
    # Cancelling a queued run frees the slot.
    r = await alice.client.post(f"{API}/content/runs/{first['run']['id']}/cancel", headers=alice.headers)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    monkeypatch.setattr(s, "generation_max_runs_per_month", 1)
    r = await alice.client.post(f"{API}/content/generate", json={"topic": "Third topic"}, headers=alice.headers)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    status = (await alice.client.get(f"{API}/content/status")).json()
    assert status["runs_this_month"] == 1 and status["active_runs"] == 0
    assert set(status["estimates"]) >= {"linkedin_post", "linkedin_article"}
    assert status["estimates"]["linkedin_article"]["max_usd"] > status["estimates"]["linkedin_post"]["max_usd"]


async def test_versions_edits_restore_and_export(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("content-versions@example.com")
    r = await alice.client.post(
        f"{API}/resources/notes",
        json={"title": "Launch notes", "body": "Inbound demo requests doubled after the founder posted weekly. " * 3},
        headers=alice.headers,
    )
    rid = r.json()["resource"]["id"] if "resource" in r.json() else r.json()["id"]
    await run_jobs(limit=5)
    await alice.client.patch(
        f"{API}/resources/{rid}", json={"usage_classifications": ["brand_knowledge"]}, headers=alice.headers
    )
    started = await generate(alice, topic="Founder posts and inbound demo requests", max_refinement_cycles=0)
    await run_jobs(limit=3)
    run = (await alice.client.get(f"{API}/content/runs/{started['run']['id']}")).json()
    draft_id = run["draft_id"]
    draft = (await alice.client.get(f"{API}/content/{draft_id}")).json()
    v1 = draft["current_version"]
    assert v1["version_number"] == 1 and v1["origin"] == "ai_generate" and "[R1]" in v1["text"]
    assert v1["doc"]["type"] == "doc" and v1["doc"]["content"][0]["type"] == "paragraph"

    edited = v1["text"].replace("Most B2B brands", "Too many B2B brands") + "\n\nNew closing line [R9]."
    r = await alice.client.post(
        f"{API}/content/{draft_id}/versions",
        json={"text": edited, "base_version_id": v1["id"], "note": "Sharper opening"},
        headers=alice.headers,
    )
    assert r.status_code == 201, r.text
    v2 = r.json()["version"]
    assert v2["origin"] == "user_edit" and v2["markers"] == ["R1"]
    assert r.json()["unreferenced_markers"] == ["R9"]
    # A stale base is refused, so two tabs cannot overwrite each other.
    r = await alice.client.post(
        f"{API}/content/{draft_id}/versions",
        json={"text": "Other edit " * 5, "base_version_id": v1["id"]},
        headers=alice.headers,
    )
    assert r.status_code == 409 and r.json()["code"] == "version_conflict"
    # Provenance of a user edit comes from the AI version it descends from.
    prov = (await alice.client.get(f"{API}/content/{draft_id}/provenance")).json()
    assert prov["origin"] == "user_edit" and prov["run"]["id"] == run["id"]
    assert [x["marker"] for x in prov["resources"]] == ["R1"]

    r = await alice.client.post(f"{API}/content/{draft_id}/versions/{v1['id']}/restore", headers=alice.headers)
    assert r.status_code == 200 and r.json()["version_number"] == 3 and r.json()["origin"] == "restore"
    assert r.json()["text"] == v1["text"]
    versions = (await alice.client.get(f"{API}/content/{draft_id}/versions")).json()
    assert [v["version_number"] for v in versions] == [3, 2, 1]

    text = (await alice.client.get(f"{API}/content/{draft_id}/export?format=linkedin_text")).text
    assert "[R1]" not in text and "Most B2B brands" in text
    md = (await alice.client.get(f"{API}/content/{draft_id}/export?format=markdown")).text
    assert "## Sources" in md and "[R1] Resource: Launch notes" in md

    r = await alice.client.patch(f"{API}/content/{draft_id}", json={"status": "final"}, headers=alice.headers)
    assert r.json()["status"] == "final" and r.json()["version_count"] == 3
    assert (await alice.client.delete(f"{API}/content/{draft_id}", headers=alice.headers)).status_code == 204
    assert (await alice.client.get(f"{API}/content/{draft_id}")).status_code == 404


async def test_selected_projects_scope_limits_resources_to_chosen_projects(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("content-scope@example.com")
    a = (await alice.client.post(f"{API}/content/projects", json={"title": "A"}, headers=alice.headers)).json()
    b = (await alice.client.post(f"{API}/content/projects", json={"title": "B"}, headers=alice.headers)).json()
    r = await alice.client.post(
        f"{API}/resources/notes",
        json={"title": "Project A brief", "body": "Founder posts doubled inbound demo requests for project A. " * 3},
        headers=alice.headers,
    )
    rid = r.json()["resource"]["id"] if "resource" in r.json() else r.json()["id"]
    await run_jobs(limit=5)
    r = await alice.client.patch(
        f"{API}/resources/{rid}",
        json={
            "usage_classifications": ["brand_knowledge"],
            "permission": {
                "scope": "selected_projects",
                "allowed_systems": ["generation_context"],
                "project_ids": [a["id"]],
            },
        },
        headers=alice.headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["permission"]["project_ids"] == [a["id"]]

    await generate(alice, topic="Founder posts and inbound demo requests", project_id=b["id"])
    await run_jobs(limit=3)
    assert 'kind="resource"' not in gen_env.writer.prompts["draft"][-1]
    await generate(alice, topic="Founder posts and inbound demo requests", project_id=a["id"])
    await run_jobs(limit=3)
    assert 'kind="resource"' in gen_env.writer.prompts["draft"][-1]
    drafts = (await alice.client.get(f"{API}/content/drafts?project_id={a['id']}")).json()
    assert len(drafts) == 1
    assert (await alice.client.get(f"{API}/content/projects/{a['id']}")).json()["draft_count"] == 1
    history = (await alice.client.get(f"{API}/content/history")).json()
    assert len(history) == 2 and all(h["status"] == "completed" for h in history)
