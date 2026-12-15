"""Writing DNA end to end: samples → analysis → evidence-validated, versioned profile → overrides → test."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.db import system_session
from app.models import AiUsage, AuditLog
from app.models.dna import DnaObservation, WritingDnaVersion, WritingExample
from tests.dna_support import API, NEWSLETTERS, POSTS, FakeWriter, paste, seed_samples
from tests.resource_support import run_jobs


@pytest.fixture(autouse=True)
def small_thresholds(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fixture corpus is short; thresholds are configuration, so scale them down (ratios unchanged)."""
    s = get_settings()
    monkeypatch.setattr(s, "dna_min_words", 150)
    monkeypatch.setattr(s, "dna_established_words", 300)


async def profile(account) -> dict:  # type: ignore[no-untyped-def]
    r = await account.client.get(f"{API}/dna/profile")
    assert r.status_code == 200, r.text
    return r.json()


async def analyse(account, path: str = "analyze") -> dict:  # type: ignore[no-untyped-def]
    r = await account.client.post(f"{API}/dna/{path}", headers=account.headers)
    assert r.status_code == 202, r.text
    done = await run_jobs(limit=20)
    assert ("dna.analyze", "succeeded") in done, done
    return await profile(account)


async def test_full_analysis_builds_an_evidence_valid_versioned_profile(make_account, writer: FakeWriter) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-alice@example.com")
    samples = await seed_samples(alice)
    ai = await paste(
        alice,
        "This was drafted by an assistant from my bullet points about strategy, teams, hiring "
        "and the way small companies make decisions under pressure.",
        authorship="ai_assisted",
    )
    assert ai["sample"]["included_in_analysis"] is False
    await run_jobs(limit=20)

    before = await profile(alice)
    assert before["status"] == "insufficient"  # no version yet
    assert before["sample_stats"]["samples"] == 8
    assert before["sample_stats"]["status"] == "established"
    assert before["sample_stats"]["content_types"] == ["linkedin_post", "newsletter"]

    p = await analyse(alice)
    assert p["status"] == "established"
    assert p["version"]["version_number"] == 1 and p["version"]["llm"] == "configured"
    assert p["analysis"]["state"] == "idle"
    keys = {o["key"] for o in p["observations"]}
    assert {
        "structural.length",
        "linguistic.recurring_expressions",
        "editorial.hooks",
        "intellectual.storytelling",
    } <= keys
    assert "stylistic.humour" not in keys and "intellectual.framing" not in keys  # invented evidence dropped
    assert "editorial.likely_errors" in keys

    bodies = {s["sample"]["id"]: s["sample"]["body"] for s in samples}
    quotes = 0
    for o in p["observations"]:
        assert o["evidence"], o["key"]
        for ev in o["evidence"]:
            if ev["kind"] == "quote":
                quotes += 1
                assert bodies[ev["example_id"]][ev["char_start"] : ev["char_end"]] == ev["quote"]
                assert "Culture eats strategy" not in ev["quote"]  # quoted text never counts as evidence
    assert quotes > 10
    hooks = next(o for o in p["observations"] if o["key"] == "editorial.hooks")
    assert hooks["support_count"] == 8 and hooks["classification"] == "consistent" and hooks["confidence"] == "high"

    q = p["quality"]
    assert q["evidence_removed_at_gate"] == 0
    assert q["samples_analysed"] == 8 and q["evidence_valid"] < q["evidence_total"]
    assert p["brief"]["text"].startswith("## Hard constraints")
    assert "recieve" in p["brief"]["text"]
    assert p["positions"] and p["use_past_positions"] is False

    async with system_session() as session:
        tasks = list(await session.scalars(select(AiUsage.task).where(AiUsage.workspace_id == alice.workspace_id)))
    assert sorted(tasks) == ["dna_sample_analysis"] * 8 + ["dna_synthesis"]


async def test_reanalysis_reuses_cached_sample_analyses_and_keeps_overrides(make_account, writer: FakeWriter) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-reanalyse@example.com")
    await seed_samples(alice)
    await run_jobs(limit=20)
    first = await analyse(alice)

    r = await alice.client.put(
        f"{API}/dna/observations/editorial.hooks",
        json={"action": "edit", "edited_statement": "Opens with a one-line provocation.", "reason": "Sharper"},
        headers=alice.headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["statement"] == "Opens with a one-line provocation." and r.json()["override"] == "edit"
    r = await alice.client.put(
        f"{API}/dna/observations/intellectual.storytelling", json={"action": "reject"}, headers=alice.headers
    )
    assert r.status_code == 200 and r.json()["applied"] is False
    bad = await alice.client.put(
        f"{API}/dna/observations/editorial.hooks", json={"action": "edit"}, headers=alice.headers
    )
    assert bad.json()["code"] == "edited_statement_required"
    missing = await alice.client.put(
        f"{API}/dna/observations/nope.nope", json={"action": "accept"}, headers=alice.headers
    )
    assert missing.status_code == 404

    again = await alice.client.post(f"{API}/dna/analyze", headers=alice.headers)
    assert again.json()["code"] == "profile_exists"

    await paste(
        alice,
        "Ship the smallest useful thing first, then listen hard to what people actually do with it. "
        "Here's the thing: usage beats opinions every time.",
    )
    await run_jobs(limit=5)
    writer.calls.clear()
    second = await analyse(alice, "reanalyze")
    assert writer.calls == ["dna_sample_analysis", "dna_synthesis"]  # only the new sample is read again
    assert second["version"]["version_number"] == 2 and second["version"]["trigger"] == "reanalysis"
    by_key = {o["key"]: o for o in second["observations"]}
    assert by_key["editorial.hooks"]["statement"] == "Opens with a one-line provocation."
    assert by_key["intellectual.storytelling"]["override"] == "reject"
    assert "Opens with a one-line provocation." in second["brief"]["text"]

    versions = (await alice.client.get(f"{API}/dna/versions")).json()
    assert [v["version_number"] for v in versions] == [2, 1]
    diff = (
        await alice.client.get(f"{API}/dna/versions/compare", params={"a": versions[1]["id"], "b": versions[0]["id"]})
    ).json()
    assert diff["from_version"] == 1 and diff["to_version"] == 2
    assert len(diff["samples_added"]) == 1 and diff["samples_removed"] == []
    assert any(c["key"] == "structural.length" for c in diff["observations_changed"]) or diff["stylometry_changed"]
    detail = (await alice.client.get(f"{API}/dna/versions/{first['version']['id']}")).json()
    assert detail["version_number"] == 1 and detail["stylometry"]["sample_count"] == 8


async def test_versions_and_observations_are_immutable(make_account, writer: FakeWriter) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-immutable@example.com")
    await seed_samples(alice)
    await run_jobs(limit=20)
    await analyse(alice)
    for statement in (
        "UPDATE writing_dna_versions SET status = 'provisional'",
        "UPDATE dna_observations SET statement = 'tampered'",
    ):
        with pytest.raises(DBAPIError, match="immutable"):
            async with system_session() as session:
                await session.execute(text(statement))


async def test_analysis_without_ai_is_stylometry_only_and_honest(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-noai@example.com")
    await seed_samples(alice)
    await run_jobs(limit=20)
    p = await analyse(alice)
    assert p["version"]["llm"] == "not_configured"
    assert {o["source"] for o in p["observations"]} == {"stylometry"}
    test = await alice.client.post(f"{API}/dna/test", json={"topic": "launch plans"}, headers=alice.headers)
    assert test.json()["code"] == "ai_not_configured"


async def test_insufficient_samples_are_refused_with_requirements(make_account) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-few@example.com")
    for body in POSTS[:2]:
        await paste(alice, body)
    await run_jobs(limit=5)
    r = await alice.client.post(f"{API}/dna/analyze", headers=alice.headers)
    assert r.status_code == 422 and r.json()["code"] == "insufficient_samples"
    assert r.json()["sample_stats"]["samples"] == 2
    p = await profile(alice)
    assert p["sample_stats"]["next_requirements"]
    assert p["brief"]["text"] == "" and p["observations"] == []


async def test_provisional_profile_applies_only_high_confidence(make_account, writer: FakeWriter) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-provisional@example.com")
    for body in POSTS[:5]:
        await paste(alice, body)
    await run_jobs(limit=10)
    p = await analyse(alice)
    assert p["status"] == "provisional"
    for o in p["observations"]:
        if o["applied"]:
            assert o["confidence"] == "high" or o["override"] in ("accept", "edit")
        elif o["not_applied_reason"] != "uncertain":
            assert o["not_applied_reason"] == "provisional_needs_high_confidence"


async def test_dna_test_reports_only_real_profile_elements(make_account, writer: FakeWriter) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-test@example.com")
    await seed_samples(alice)
    await run_jobs(limit=20)
    await analyse(alice)
    r = await alice.client.put(
        f"{API}/dna/profile",
        json={"preferences": [{"kind": "banned_phrase", "value": "ship smaller"}]},
        headers=alice.headers,
    )
    assert r.status_code == 200 and r.json()["preferences"][0]["value"] == "ship smaller"
    r = await alice.client.post(f"{API}/dna/test", json={"topic": "planning a product launch"}, headers=alice.headers)
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert ("dna.test", "succeeded") in await run_jobs(limit=5)
    job = (await alice.client.get(f"{API}/jobs/{job_id}")).json()
    result = job["result"]
    assert result["draft"].startswith("Most launch plans")
    assert result["applied"] and all(a["key"] != "made.up" for a in result["applied"])
    assert result["banned_phrase_violations"] == ["ship smaller"]
    assert result["version_number"] == 1 and len(result["exemplar_ids"]) == 2


async def test_document_upload_creates_samples_and_delete_cascades(make_account) -> None:  # type: ignore[no-untyped-def]
    from tests.resource_support import make_docx

    alice = await make_account("dna-docs@example.com")
    docx = make_docx([("Normal", NEWSLETTERS[0]), ("Normal", NEWSLETTERS[1])])
    txt = POSTS[0].encode()
    r = await alice.client.post(
        f"{API}/documents/upload",
        files=[("files", ("issue.docx", docx)), ("files", ("post.txt", txt)), ("files", ("evil.exe", b"MZ"))],
        data={"content_type": "newsletter", "authorship": "me"},
        headers=alice.headers,
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(body["documents"]) == 2 and body["rejected"][0]["code"] == "unsupported_type"
    done = await run_jobs(limit=10)
    assert done.count(("dna.process_document", "succeeded")) == 2
    docs = (await alice.client.get(f"{API}/documents")).json()
    assert all(d["status"] == "ready" and len(d["sample_ids"]) == 1 for d in docs)
    samples = (await alice.client.get(f"{API}/dna/samples")).json()
    assert samples["total"] == 2 and all(s["status"] == "ready" for s in samples["items"])

    dup = await alice.client.post(
        f"{API}/documents/upload", files=[("files", ("again.txt", txt))], headers=alice.headers
    )
    assert dup.status_code == 422 and dup.json()["code"] == "duplicate_document"
    same_text = await alice.client.post(f"{API}/dna/samples", json={"body": POSTS[0]}, headers=alice.headers)
    assert same_text.status_code == 409 and same_text.json()["code"] == "duplicate_sample"

    doc = next(d for d in docs if d["filename"] == "post.txt")
    assert (await alice.client.delete(f"{API}/documents/{doc['id']}", headers=alice.headers)).status_code == 204
    assert (await alice.client.get(f"{API}/dna/samples")).json()["total"] == 1


async def test_delete_all_requires_password_and_removes_everything(make_account, writer: FakeWriter) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("dna-delete@example.com")
    bob = await make_account("dna-delete-bob@example.com")
    await seed_samples(alice)
    await paste(bob, POSTS[0])
    await run_jobs(limit=25)
    await analyse(alice)
    await alice.client.put(
        f"{API}/dna/profile",
        json={"preferences": [{"kind": "content_rule", "value": "No politics"}]},
        headers=alice.headers,
    )

    wrong = await alice.client.request("DELETE", f"{API}/dna", json={"password": "wrong"}, headers=alice.headers)
    assert wrong.status_code == 422 and wrong.json()["code"] == "invalid_password"
    ok = await alice.client.request("DELETE", f"{API}/dna", json={"password": alice.password}, headers=alice.headers)
    assert ok.status_code == 204

    async with system_session() as session:
        for model in (WritingExample, WritingDnaVersion, DnaObservation):
            count = await session.scalar(
                select(func.count()).select_from(model).where(model.workspace_id == alice.workspace_id)
            )
            assert count == 0, model
        bob_left = await session.scalar(
            select(func.count()).select_from(WritingExample).where(WritingExample.workspace_id == bob.workspace_id)
        )
        assert bob_left == 1
        audit = await session.scalar(select(AuditLog).where(AuditLog.action == "dna.deleted"))
        assert audit is not None and audit.event_metadata == {"samples": 8, "documents": 0}
    p = await profile(alice)
    assert p["observations"] == [] and p["preferences"] == [] and p["version"] is None
