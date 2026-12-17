"""Workflow G (feedback and learning): edits and ratings are stored; repeated edit patterns become proposals; the
Writing DNA changes only when the user approves one, and a rejected proposal never comes back."""

from __future__ import annotations

from sqlalchemy import select

from app.core.db import system_session, workspace_session
from app.models.dna import UserWritingPreference, WritingDnaVersion
from app.models.evaluation import LearningEvent, UserFeedback
from tests.dna_support import seed_samples
from tests.generation_support import API, GenerationEnv, generate
from tests.mastery_support import seed
from tests.resource_support import run_jobs

STOCK = ("Here's the thing: ", "Plain and simple. ")


async def _draft(account) -> dict:  # type: ignore[no-untyped-def]
    started = await generate(account, mode="analytical", max_refinement_cycles=0)
    assert ("generation.run", "succeeded") in await run_jobs(limit=5)
    run = (await account.client.get(f"{API}/content/runs/{started['run']['id']}")).json()
    return (await account.client.get(f"{API}/content/{run['draft_id']}")).json()


async def _edit_out_stock_phrases(account, draft: dict) -> dict:  # type: ignore[no-untyped-def]
    text = draft["current_version"]["text"]
    for phrase in STOCK:
        text = text.replace(phrase, "")
    text = text.replace("people trust people", "People trust people")
    r = await account.client.post(
        f"{API}/content/{draft['id']}/versions",
        json={"text": text, "base_version_id": draft["current_version"]["id"]},
        headers=account.headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _profile(account) -> None:  # type: ignore[no-untyped-def]
    await seed_samples(account)
    await run_jobs(limit=30)
    r = await account.client.post(f"{API}/dna/analyze", headers=account.headers)
    assert r.status_code == 202, r.text
    assert ("dna.analyze", "succeeded") in await run_jobs(limit=20)


async def test_repeated_edits_propose_and_approval_creates_a_learning_version(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("learn-alice@example.com")
    await _profile(alice)
    before = (await alice.client.get(f"{API}/dna/profile")).json()
    assert before["version"]["trigger"] == "initial"

    saved = [await _edit_out_stock_phrases(alice, await _draft(alice)) for _ in range(3)]
    assert saved[0]["learning_proposals"] == [] and saved[1]["learning_proposals"] == []
    proposals = {p["pattern_key"]: p for p in saved[2]["learning_proposals"]}
    assert {"phrase:here's the thing", "phrase:plain and simple"} <= set(proposals)
    proposal = proposals["phrase:here's the thing"]
    assert proposal["status"] == "proposed"
    assert proposal["payload"]["preference"] == {"kind": "banned_phrase", "value": "here's the thing"}
    assert proposal["payload"]["evidence"]["occurrences"] == 3

    # Nothing has changed yet: proposals are not preferences.
    profile = (await alice.client.get(f"{API}/dna/profile")).json()
    assert profile["version"]["id"] == before["version"]["id"]
    assert not any(p["source"] == "learned_approved" for p in profile["preferences"])

    listed = (await alice.client.get(f"{API}/learning?status=proposed")).json()
    assert {p["pattern_key"] for p in listed} >= set(proposals)

    r = await alice.client.post(f"{API}/learning/{proposal['id']}/approve", headers=alice.headers)
    assert r.status_code == 200, r.text
    applied = r.json()
    assert applied["status"] == "applied" and applied["resulting_preference_id"] and applied["resulting_dna_version_id"]
    profile = (await alice.client.get(f"{API}/dna/profile")).json()
    assert profile["version"]["id"] == applied["resulting_dna_version_id"]
    assert profile["version"]["trigger"] == "learning"
    assert profile["version"]["observation_count"] == before["version"]["observation_count"]
    assert {"kind": "banned_phrase", "value": "here's the thing", "source": "learned_approved"} in [
        {k: p[k] for k in ("kind", "value", "source")} for p in profile["preferences"]
    ]
    assert "here's the thing" in profile["brief"]["text"].lower()
    again = await alice.client.post(f"{API}/learning/{proposal['id']}/approve", headers=alice.headers)
    assert again.status_code == 409 and again.json()["code"] == "learning_event_decided"
    async with system_session() as db:
        version = await db.get(WritingDnaVersion, applied["resulting_dna_version_id"])
        assert version is not None
        assert version.model_info["learning_event_id"] == proposal["id"]
        assert version.snapshot["learning"]["from_version"] == before["version"]["version_number"]

    # The rules editor saves the full list: a learned rule in it keeps its source and is not duplicated.
    rules = [{"kind": p["kind"], "value": p["value"]} for p in profile["preferences"]]
    r = await alice.client.put(
        f"{API}/dna/profile",
        json={"preferences": [*rules, {"kind": "preference", "value": "Short paragraphs."}]},
        headers=alice.headers,
    )
    assert r.status_code == 200, r.text
    learned = [p for p in r.json()["preferences"] if p["value"] == "here's the thing"]
    assert [p["source"] for p in learned] == ["learned_approved"]

    # Rejection is final: the same pattern is never proposed again.
    other = proposals["phrase:plain and simple"]
    r = await alice.client.post(f"{API}/learning/{other['id']}/reject", headers=alice.headers)
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    profile_after_reject = (await alice.client.get(f"{API}/dna/profile")).json()
    assert profile_after_reject["version"]["id"] == profile["version"]["id"]
    fourth = await _edit_out_stock_phrases(alice, await _draft(alice))
    assert "phrase:plain and simple" not in {p["pattern_key"] for p in fourth["learning_proposals"]}
    # An approved pattern is now a preference, so it is not proposed again either.
    assert "phrase:here's the thing" not in {p["pattern_key"] for p in fourth["learning_proposals"]}

    # Removing the learned rule in the editor removes it, and the decided proposal does not come back.
    r = await alice.client.put(
        f"{API}/dna/profile",
        json={"preferences": [{"kind": "preference", "value": "Short paragraphs."}]},
        headers=alice.headers,
    )
    assert r.status_code == 200, r.text
    assert not any(p["source"] == "learned_approved" for p in r.json()["preferences"])
    fifth = await _edit_out_stock_phrases(alice, await _draft(alice))
    assert "phrase:here's the thing" not in {p["pattern_key"] for p in fifth["learning_proposals"]}


async def test_edits_to_user_versions_are_not_learned_from(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    bob = await make_account("learn-bob@example.com")
    draft = await _draft(bob)
    first = await _edit_out_stock_phrases(bob, draft)
    r = await bob.client.post(
        f"{API}/content/{draft['id']}/versions",
        json={"text": first["version"]["text"] + " One more line.", "base_version_id": first["version"]["id"]},
        headers=bob.headers,
    )
    assert r.status_code == 201
    async with system_session() as db:
        kinds = list(await db.scalars(select(UserFeedback.kind)))
    assert kinds == ["edit_diff"]  # only the edit over the AI-written version


async def test_feedback_rating_thumbs_comment_and_finding_responses(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    carol = await make_account("feedback-carol@example.com")
    draft = await _draft(carol)
    url = f"{API}/content/{draft['id']}/feedback"
    for body in (
        {"kind": "rating", "rating": 2},
        {"kind": "rating", "rating": 4},
        {"kind": "thumbs", "thumbs": "up"},
        {"kind": "comment", "comment": "Good opening, weak close."},
    ):
        r = await carol.client.post(url, json=body, headers=carol.headers)
        assert r.status_code == 201, r.text
    bad = await carol.client.post(url, json={"kind": "rating"}, headers=carol.headers)
    assert bad.status_code == 422 and bad.json()["code"] == "rating_required"
    bad = await carol.client.post(url, json={"kind": "rating", "rating": 6}, headers=carol.headers)
    assert bad.status_code == 422

    evaluation = (await carol.client.get(f"{API}/content/{draft['id']}/evaluation")).json()
    assert evaluation["rating"] == 4 and evaluation["thumbs"] == "up"
    finding = next(f for f in evaluation["evaluation"]["findings"] if f["type"] == "ai_cliche")
    assert finding["user_response"] is None
    r = await carol.client.post(
        url, json={"kind": "suggestion_rejected", "finding_id": finding["id"]}, headers=carol.headers
    )
    assert r.status_code == 201 and r.json()["target_type"] == "finding"
    r = await carol.client.post(
        url, json={"kind": "suggestion_accepted", "finding_id": finding["id"]}, headers=carol.headers
    )
    assert r.status_code == 201
    evaluation = (await carol.client.get(f"{API}/content/{draft['id']}/evaluation")).json()
    responses = {f["id"]: f["user_response"] for f in evaluation["evaluation"]["findings"]}
    assert responses[finding["id"]] == "accepted"  # the latest response wins

    # A finding from another draft cannot be answered through this one.
    other = await _draft(carol)
    other_eval = (await carol.client.get(f"{API}/content/{other['id']}/evaluation")).json()["evaluation"]
    r = await carol.client.post(
        url, json={"kind": "suggestion_accepted", "finding_id": other_eval["findings"][0]["id"]}, headers=carol.headers
    )
    assert r.status_code == 422 and r.json()["code"] == "finding_not_found"
    # Feedback never touches the Writing DNA.
    async with system_session() as db:
        assert list(await db.scalars(select(UserWritingPreference))) == []
        assert list(await db.scalars(select(LearningEvent))) == []


async def test_review_learning_and_feedback_are_isolated_between_workspaces(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("iso-alice@example.com")
    mallory = await make_account("iso-mallory@example.com")
    drafts = [await _draft(alice) for _ in range(3)]
    saved = [await _edit_out_stock_phrases(alice, d) for d in drafts]
    proposal = saved[-1]["learning_proposals"][0]
    draft_id = drafts[0]["id"]

    assert (await mallory.client.get(f"{API}/content/{draft_id}/evaluation")).status_code == 404
    r = await mallory.client.post(f"{API}/content/{draft_id}/review", json={"refine": False}, headers=mallory.headers)
    assert r.status_code == 404
    r = await mallory.client.post(
        f"{API}/content/{draft_id}/feedback", json={"kind": "thumbs", "thumbs": "down"}, headers=mallory.headers
    )
    assert r.status_code == 404
    assert (await mallory.client.get(f"{API}/learning")).json() == []
    r = await mallory.client.post(f"{API}/learning/{proposal['id']}/approve", headers=mallory.headers)
    assert r.status_code == 404
    async with workspace_session(mallory.workspace_id) as db:
        assert list(await db.scalars(select(LearningEvent))) == []
        assert list(await db.scalars(select(UserFeedback))) == []
