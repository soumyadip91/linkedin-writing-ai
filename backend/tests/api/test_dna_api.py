"""Writing DNA API: validation, ownership and tenant isolation, corpus separation, export."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import select, text

from app.core.db import get_sessionmaker, workspace_session
from app.models.dna import WritingExample
from tests.dna_support import API, POSTS, paste
from tests.resource_support import run_jobs


async def test_sample_validation_and_authorship_rules(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-api-validate@example.com")
    short = await alice.client.post(f"{API}/dna/samples", json={"body": "Too short."}, headers=alice.headers)
    assert short.status_code == 422 and short.json()["code"] == "sample_too_short"
    huge = await alice.client.post(f"{API}/dna/samples", json={"body": "word " * 12_000}, headers=alice.headers)
    assert huge.json()["code"] == "sample_too_long"
    bad_type = await alice.client.post(
        f"{API}/dna/samples", json={"body": POSTS[0], "content_type": "tweet"}, headers=alice.headers
    )
    assert bad_type.status_code == 422
    ai_in = await alice.client.post(
        f"{API}/dna/samples",
        json={"body": POSTS[0], "authorship": "ai_assisted", "included_in_analysis": True},
        headers=alice.headers,
    )
    assert ai_in.json()["code"] == "ai_assisted_excluded"

    created = (await paste(alice, POSTS[0], title="Hiring", topic="hiring"))["sample"]
    assert created["title"] == "Hiring" and created["included_in_analysis"] is True
    sid = created["id"]
    r = await alice.client.patch(f"{API}/dna/samples/{sid}", json={"authorship": "ai_assisted"}, headers=alice.headers)
    assert r.status_code == 200 and r.json()["included_in_analysis"] is False
    r = await alice.client.patch(f"{API}/dna/samples/{sid}", json={"included_in_analysis": True}, headers=alice.headers)
    assert r.json()["code"] == "ai_assisted_excluded"
    r = await alice.client.patch(
        f"{API}/dna/samples/{sid}",
        json={"authorship": "me", "included_in_analysis": True, "is_representative": True},
        headers=alice.headers,
    )
    assert r.json()["included_in_analysis"] is True and r.json()["is_representative"] is True

    await run_jobs(limit=3)
    r = await alice.client.patch(
        f"{API}/dna/samples/{sid}", json={"body": POSTS[1] + "\n\nEdited."}, headers=alice.headers
    )
    assert r.json()["status"] == "pending"
    assert ("dna.process_sample", "succeeded") in await run_jobs(limit=3)
    listed = (await alice.client.get(f"{API}/dna/samples", params={"q": "hir"})).json()
    assert listed["total"] == 1 and listed["items"][0]["status"] == "ready"
    assert (await alice.client.get(f"{API}/dna/samples", params={"q": "100%_"})).json()["total"] == 0


async def test_unverified_users_cannot_add_samples(make_account) -> None:  # type: ignore[no-untyped-def]
    carol = await make_account("dna-unverified@example.com", verify=False)
    r = await carol.client.post(f"{API}/dna/samples", json={"body": POSTS[0]}, headers=carol.headers)
    assert r.status_code == 403


async def test_workspaces_cannot_see_or_touch_each_others_dna(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-iso-alice@example.com")
    bob = await make_account("dna-iso-bob@example.com")
    sample = (await paste(alice, POSTS[0]))["sample"]
    up = await alice.client.post(
        f"{API}/documents/upload", files=[("files", ("p.txt", POSTS[1].encode()))], headers=alice.headers
    )
    doc_id = up.json()["documents"][0]["id"]
    await run_jobs(limit=5)

    for method, path, body in (
        ("GET", f"/dna/samples/{sample['id']}", None),
        ("PATCH", f"/dna/samples/{sample['id']}", {"title": "mine now"}),
        ("DELETE", f"/dna/samples/{sample['id']}", None),
        ("POST", f"/dna/samples/{sample['id']}/reprocess", None),
        ("GET", f"/documents/{doc_id}", None),
        ("DELETE", f"/documents/{doc_id}", None),
        ("GET", f"/dna/versions/{uuid.uuid4()}", None),
    ):
        r = await bob.client.request(method, f"{API}{path}", json=body, headers=bob.headers)
        assert r.status_code == 404, (method, path, r.status_code)
    assert (await bob.client.get(f"{API}/dna/samples")).json()["total"] == 0
    assert (await bob.client.get(f"{API}/documents")).json() == []
    assert (await bob.client.get(f"{API}/dna/profile")).json()["sample_stats"]["samples"] == 0

    # Row-level security holds even for a raw query that forgets the workspace filter.
    async with workspace_session(bob.workspace_id, get_sessionmaker()) as session:
        assert (await session.execute(select(WritingExample))).all() == []
        assert (await session.execute(text("SELECT count(*) FROM uploaded_documents"))).scalar() == 0
    still = await alice.client.get(f"{API}/dna/samples/{sample['id']}")
    assert still.status_code == 200 and still.json()["title"] != "mine now"


async def test_resources_reach_dna_only_by_explicit_import_of_a_confirmed_sample(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-import@example.com")
    general = await alice.client.post(
        f"{API}/resources/notes", json={"title": "Guide", "body": POSTS[2]}, headers=alice.headers
    )
    personal = await alice.client.post(
        f"{API}/resources/notes",
        json={"title": "My old post", "body": POSTS[3], "usage_classifications": ["personal_writing_sample"]},
        headers=alice.headers,
    )
    await run_jobs(limit=10)
    assert (await alice.client.get(f"{API}/dna/samples")).json()["total"] == 0  # nothing flows automatically

    r = await alice.client.post(
        f"{API}/dna/samples/import-resource",
        json={"resource_id": general.json()["resource"]["id"]},
        headers=alice.headers,
    )
    assert r.status_code == 422 and r.json()["code"] == "not_a_personal_sample"
    r = await alice.client.post(
        f"{API}/dna/samples/import-resource",
        json={"resource_id": personal.json()["resource"]["id"]},
        headers=alice.headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["sample"]["source_resource_id"] == personal.json()["resource"]["id"]
    assert r.json()["sample"]["title"] == "My old post"

    bob = await make_account("dna-import-bob@example.com")
    r = await bob.client.post(
        f"{API}/dna/samples/import-resource",
        json={"resource_id": personal.json()["resource"]["id"]},
        headers=bob.headers,
    )
    assert r.status_code == 404


async def test_export_json_and_markdown(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-export@example.com")
    await paste(alice, POSTS[0])
    await alice.client.put(
        f"{API}/dna/profile",
        json={"preferences": [{"kind": "banned_phrase", "value": "synergy"}], "single_content_type": True},
        headers=alice.headers,
    )
    r = await alice.client.get(f"{API}/dna/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = json.loads(r.text)
    assert data["samples"][0]["body"].startswith("Most advice")
    assert data["profile"]["preferences"][0]["value"] == "synergy" and data["profile"]["single_content_type"]
    md = await alice.client.get(f"{API}/dna/export", params={"format": "markdown"})
    assert md.headers["content-type"].startswith("text/markdown") and "synergy" in md.text


async def test_options_report_configuration_honestly(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-options@example.com")
    r = (await alice.client.get(f"{API}/dna/options")).json()
    assert r["llm_configured"] is False and r["embeddings_configured"] is False
    assert r["thresholds"]["min_samples"] == 3 and "formatting" in r["layers"]
