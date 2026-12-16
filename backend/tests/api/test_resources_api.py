"""Resource library API: validation, ownership, lifecycle, taxonomy and permissions."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.db import system_session
from app.models import AuditLog
from tests.resource_support import make_docx, make_pdf, run_jobs

API = "/api/v1"


async def upload(account, name: str, data: bytes, **form: str):  # type: ignore[no-untyped-def]
    return await account.client.post(
        f"{API}/resources/upload", files={"file": (name, data)}, data=form, headers=account.headers
    )


async def test_upload_validates_and_detects_duplicates(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-up@example.com")
    pdf = make_pdf(["Hello world, this is a report about pricing."])
    r = await upload(
        alice,
        "report.pdf",
        pdf,
        title="My report",
        usage_classifications="research_reference,industry_knowledge",
        tags="Pricing, SaaS,pricing",
    )
    assert r.status_code == 201, r.text
    body = r.json()["resource"]
    assert body["title"] == "My report"
    assert body["classification_confirmed"] is True
    assert body["permission"]["allowed_systems"] == ["generation_context", "critic_evidence", "research_evidence"]
    assert body["tags"] == ["Pricing", "SaaS"]
    assert body["file"]["mime_type"] == "application/pdf"

    dup = await upload(alice, "copy.pdf", pdf)
    assert dup.status_code == 409
    assert dup.json()["code"] == "duplicate_resource"
    assert dup.json()["resource_id"] == body["id"]

    bad = await upload(alice, "evil.pdf", b"MZ not a pdf at all")
    assert bad.status_code == 422
    assert bad.json()["code"] == "type_mismatch"
    macro = await upload(alice, "evil.docm", b"PK\x03\x04")
    assert macro.json()["code"] == "unsupported_type"
    bad_class = await upload(alice, "x.txt", b"Some text for a note", usage_classifications="root_access")
    assert bad_class.json()["code"] == "invalid_classification"


async def test_oversized_upload_is_rejected_before_parsing(make_account, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    from app.core.config import get_settings

    alice = await make_account("alice-big@example.com")
    monkeypatch.setattr(get_settings(), "upload_max_bytes", 1024)
    r = await upload(alice, "big.txt", b"a" * (200 * 1024))
    assert r.status_code == 413
    assert r.json()["code"] == "file_too_large"


async def test_unverified_users_cannot_ingest(make_account) -> None:  # type: ignore[no-untyped-def]
    eve = await make_account("eve-unverified@example.com", verify=False)
    r = await upload(eve, "a.txt", b"Some reasonably long text body here.")
    assert r.status_code == 403
    assert r.json()["code"] == "email_not_verified"


async def test_import_url_rejects_unsafe_addresses_up_front(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-ssrf@example.com")
    for url, code in [
        ("http://169.254.169.254/latest/meta-data/", "ssrf_blocked"),
        ("http://localhost:8000/admin", "port_not_allowed"),
        ("http://user:pw@example.com/", "credentials_in_url"),
    ]:
        r = await alice.client.post(f"{API}/resources/import-url", json={"url": url}, headers=alice.headers)
        assert r.status_code == 422, url
        assert r.json()["code"] == code, url
    r = await alice.client.post(
        f"{API}/resources/import-url", json={"url": "file:///etc/passwd"}, headers=alice.headers
    )
    assert r.status_code == 422


async def test_resources_are_invisible_and_immutable_across_workspaces(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-own@example.com")
    bob = await make_account("bob-own@example.com")
    created = await bob.client.post(
        f"{API}/resources/notes",
        json={"title": "Bob's plan", "body": "Confidential plan for next quarter launch."},
        headers=bob.headers,
    )
    rid = created.json()["resource"]["id"]
    assert (await alice.client.get(f"{API}/resources")).json()["total"] == 0
    for method, path, kwargs in [
        ("get", f"/resources/{rid}", {}),
        ("patch", f"/resources/{rid}", {"json": {"title": "pwned"}}),
        ("delete", f"/resources/{rid}?permanent=true", {}),
        ("post", f"/resources/{rid}/restore", {}),
        ("post", f"/resources/{rid}/reprocess", {}),
        ("get", f"/resources/{rid}/segments", {}),
        ("get", f"/resources/{rid}/download", {}),
        ("get", f"/resources/{rid}/usage", {}),
    ]:
        r = await getattr(alice.client, method)(f"{API}{path}", headers=alice.headers, **kwargs)
        assert r.status_code == 404, (method, path, r.status_code)
    # Alice cannot attach Bob's resource to her collection either.
    col = (await alice.client.post(f"{API}/resource-collections", json={"name": "Mine"}, headers=alice.headers)).json()
    r = await alice.client.post(
        f"{API}/resource-collections/{col['id']}/items", json={"resource_ids": [rid]}, headers=alice.headers
    )
    assert r.status_code == 404
    assert (await bob.client.get(f"{API}/resources/{rid}")).json()["title"] == "Bob's plan"


async def test_update_permissions_and_audit(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-perm@example.com")
    rid = (
        await alice.client.post(
            f"{API}/resources/notes",
            json={"title": "Sample", "body": "A post I wrote about leadership and teams."},
            headers=alice.headers,
        )
    ).json()["resource"]["id"]

    r = await alice.client.patch(
        f"{API}/resources/{rid}", json={"permission": {"allowed_systems": ["dna_reference"]}}, headers=alice.headers
    )
    assert r.status_code == 422
    assert r.json()["code"] == "dna_requires_personal_sample"

    r = await alice.client.patch(
        f"{API}/resources/{rid}", json={"usage_classifications": ["personal_writing_sample"]}, headers=alice.headers
    )
    assert r.status_code == 200
    assert r.json()["permission"]["allowed_systems"] == ["dna_reference"]

    r = await alice.client.patch(
        f"{API}/resources/{rid}", json={"permission": {"scope": "selected_projects"}}, headers=alice.headers
    )
    assert r.status_code == 422
    assert r.json()["code"] == "projects_required"

    r = await alice.client.patch(
        f"{API}/resources/{rid}",
        json={
            "title": "  Leadership   sample ",
            "metadata": {"author": "Alice", "published_at": "2026-01-31"},
            "tags": ["leadership"],
            "description": "Mine",
        },
        headers=alice.headers,
    )
    body = r.json()
    assert body["title"] == "Leadership sample"
    assert body["metadata"]["author"] == "Alice"
    assert body["metadata"]["published_at"] == "2026-01-31"
    assert body["tags"] == ["leadership"]

    async with system_session() as s:
        actions = list(await s.scalars(select(AuditLog.action).where(AuditLog.workspace_id == alice.workspace_id)))
    assert "resource.created" in actions
    assert "resource.permissions_changed" in actions


async def test_soft_delete_restore_and_permanent_delete(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-del@example.com")
    brief = make_docx([("Heading 1", "Brief"), ("Normal", "Launch brief text " * 20)])
    r = await upload(alice, "brief.docx", brief)
    rid = r.json()["resource"]["id"]
    assert (await alice.client.delete(f"{API}/resources/{rid}", headers=alice.headers)).status_code == 204
    assert (await alice.client.get(f"{API}/resources")).json()["total"] == 0
    trash = (await alice.client.get(f"{API}/resources?trash=true")).json()
    assert [i["id"] for i in trash["items"]] == [rid]
    # A deleted file can be uploaded again (duplicates are checked only among live resources) ...
    again = await upload(alice, "brief.docx", brief)
    assert again.status_code == 201
    # ... and then restoring the deleted copy would duplicate it.
    assert (await alice.client.post(f"{API}/resources/{rid}/restore", headers=alice.headers)).status_code == 409
    assert (
        await alice.client.delete(
            f"{API}/resources/{again.json()['resource']['id']}?permanent=true", headers=alice.headers
        )
    ).status_code == 204
    restored = await alice.client.post(f"{API}/resources/{rid}/restore", headers=alice.headers)
    assert restored.status_code == 200
    assert restored.json()["deleted_at"] is None
    download = await alice.client.get(f"{API}/resources/{rid}/download")
    assert download.status_code == 200
    assert download.headers["content-disposition"] == 'attachment; filename="brief.docx"'
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.content.startswith(b"PK")


async def test_listing_filters_and_text_query(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-list@example.com")
    await alice.client.post(
        f"{API}/resources/notes",
        json={"title": "Pricing memo", "body": "Value based pricing for enterprise buyers.", "tags": ["pricing"]},
        headers=alice.headers,
    )
    await alice.client.post(
        f"{API}/resources/notes",
        json={
            "title": "Hiring memo",
            "body": "Structured interviews for senior engineers.",
            "usage_classifications": ["brand_knowledge"],
        },
        headers=alice.headers,
    )
    await run_jobs()
    get = alice.client.get
    assert (await get(f"{API}/resources?q=enterprise")).json()["items"][0]["title"] == "Pricing memo"
    assert (await get(f"{API}/resources?q=pricing%20memo&sort=relevance")).json()["total"] == 1
    assert (await get(f"{API}/resources?tag=PRICING")).json()["total"] == 1
    assert (await get(f"{API}/resources?classification=brand_knowledge")).json()["items"][0]["title"] == "Hiring memo"
    assert (await get(f"{API}/resources?type=note&sort=title")).json()["items"][0]["title"] == "Hiring memo"
    assert (await get(f"{API}/resources?status=failed")).json()["total"] == 2  # no embeddings configured in tests
    assert (await get(f"{API}/resources?q=%25")).json()["total"] == 0  # LIKE wildcards are escaped
    assert (await get(f"{API}/resources?status=bogus")).status_code == 422


async def test_taxonomy_crud(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-tax@example.com")
    bob = await make_account("bob-tax@example.com")
    cats = (await alice.client.get(f"{API}/resource-categories")).json()
    system = [c for c in cats if c["is_system"]]
    assert len(system) == 9
    r = await alice.client.patch(
        f"{API}/resource-categories/{system[0]['id']}", json={"name": "x"}, headers=alice.headers
    )
    assert r.json()["code"] == "system_category"
    mine = (
        await alice.client.post(f"{API}/resource-categories", json={"name": "Client work"}, headers=alice.headers)
    ).json()
    assert mine["slug"] == "client-work"
    assert (
        await alice.client.post(f"{API}/resource-categories", json={"name": "Client Work!"}, headers=alice.headers)
    ).status_code == 409
    assert all(c["id"] != mine["id"] for c in (await bob.client.get(f"{API}/resource-categories")).json())
    assert (await bob.client.delete(f"{API}/resource-categories/{mine['id']}", headers=bob.headers)).status_code == 404

    parent = (
        await alice.client.post(f"{API}/resource-collections", json={"name": "Clients"}, headers=alice.headers)
    ).json()
    child = (
        await alice.client.post(
            f"{API}/resource-collections", json={"name": "Acme", "parent_id": parent["id"]}, headers=alice.headers
        )
    ).json()
    cycle = await alice.client.patch(
        f"{API}/resource-collections/{parent['id']}", json={"parent_id": child["id"]}, headers=alice.headers
    )
    assert cycle.json()["code"] == "invalid_parent"
    assert (
        await alice.client.post(
            f"{API}/resource-collections", json={"name": "Acme", "parent_id": parent["id"]}, headers=alice.headers
        )
    ).status_code == 409

    rid = (
        await alice.client.post(
            f"{API}/resources/notes",
            json={
                "title": "N",
                "body": "A note with enough text in it.",
                "collection_ids": [child["id"]],
                "tags": ["Alpha"],
            },
            headers=alice.headers,
        )
    ).json()["resource"]["id"]
    cols = {c["name"]: c["resource_count"] for c in (await alice.client.get(f"{API}/resource-collections")).json()}
    assert cols == {"Acme": 1, "Clients": 0}
    tags = (await alice.client.get(f"{API}/resource-tags")).json()
    assert [(t["name"], t["resource_count"]) for t in tags] == [("Alpha", 1)]
    renamed = await alice.client.patch(
        f"{API}/resource-tags/{tags[0]['id']}", json={"name": "Beta"}, headers=alice.headers
    )
    assert renamed.json()["name"] == "Beta"
    assert (await alice.client.get(f"{API}/resources/{rid}")).json()["tags"] == ["Beta"]
    assert (
        await alice.client.delete(f"{API}/resource-collections/{child['id']}/items/{rid}", headers=alice.headers)
    ).status_code == 204
    assert (await alice.client.get(f"{API}/resources/{rid}")).json()["collections"] == []


async def test_options_and_usage_scaffold(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-opt@example.com")
    options = (await alice.client.get(f"{API}/resources/options")).json()
    assert options["semantic_search_available"] is False
    assert options["default_systems"]["general_reference"] == []
    assert ".pdf" in options["accepted_extensions"]
    rid = (
        await alice.client.post(
            f"{API}/resources/notes", json={"title": "N", "body": "Enough text for a note body."}, headers=alice.headers
        )
    ).json()["resource"]["id"]
    usage = (await alice.client.get(f"{API}/resources/{rid}/usage")).json()
    assert usage == {
        "items": [],
        "available": False,
        "note": "Usage history starts recording when content generation is introduced.",
    }


async def test_mutations_require_csrf(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-csrf@example.com")
    r = await alice.client.post(f"{API}/resources/notes", json={"title": "N", "body": "Enough text for a note body."})
    assert r.status_code == 403
