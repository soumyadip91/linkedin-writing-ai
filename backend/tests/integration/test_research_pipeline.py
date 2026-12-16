"""End-to-end research runs with a fake search provider, a fake web and a fake model (real pipeline code)."""

from __future__ import annotations

import re
import uuid

import pytest
from sqlalchemy import select

from app.core.db import system_session
from app.domain.storage import get_storage
from app.models import AiUsage, BackgroundJob
from app.models.research import ResearchClaimSource, ResearchSession, ResearchSource
from tests.research_support import API, CAROUSEL, FABRICATED, FOUNDER, OLD, STAT, SURVEY, ResearchEnv, start
from tests.resource_support import run_jobs


async def _claims(account, session_id: str) -> list[dict]:  # type: ignore[no-untyped-def]
    r = await account.client.get(f"{API}/research/{session_id}/claims", headers=account.headers)
    assert r.status_code == 200, r.text
    return r.json()


async def test_full_run_verifies_quotes_and_applies_status_rules(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    alice = await make_account("alice-research@example.com")
    created = await start(alice, questions=["Does founder-led content work?"])
    assert created["status"] == "queued"

    assert await run_jobs() == [("research.run", "succeeded")]

    r = await alice.client.get(f"{API}/research/{created['id']}", headers=alice.headers)
    detail = r.json()
    assert detail["status"] == "completed", detail
    assert detail["progress_pct"] == 100
    assert detail["query_plan"]["source"] == "ai"
    queries = [q["query"] for q in detail["query_plan"]["queries"]]
    assert queries[0] == "LinkedIn content and B2B buying"  # the user's own topic is always searched
    assert len(queries) == len({q.lower() for q in queries})
    assert research_env.search.queries == queries
    assert detail["search_calls"] == len(queries)
    assert float(detail["search_cost_usd"]) > 0

    # Sources: the private address was rejected before any request, the login wall is recorded as failed.
    sources = (await alice.client.get(f"{API}/research/{created['id']}/sources", headers=alice.headers)).json()
    by_url = {s["url"]: s for s in sources}
    assert not any("10.0.0.5" in s["url"] for s in sources)
    assert by_url["https://www.login-wall.com/report"]["fetch_status"] == "failed"
    assert by_url["https://www.bls.gov/report"]["authority_tier"] == 1
    assert by_url["https://www.reuters.com/business/linkedin"]["authority_tier"] == 2
    assert by_url["https://medium.com/@writer/carousels"]["authority_tier"] == 4
    assert all(s["number"] is not None for s in sources if s["fetch_status"] == "fetched")
    assert detail["stats"]["sources_fetched"] == 6
    assert detail["stats"]["sources_failed"] == 1

    claims = await _claims(alice, created["id"])
    by_statement = {c["statement"]: c for c in claims}
    assert by_statement[STAT]["status"] == "conflicting"  # 42% (two sources) vs 75%
    assert by_statement[STAT]["claim_type"] == "statistic"
    assert "42" in by_statement[STAT]["status_reason"] and "75" in by_statement[STAT]["status_reason"]
    assert by_statement[FOUNDER]["status"] == "supported"  # two independent owners
    assert by_statement[SURVEY]["status"] == "supported"  # one primary (T1) source
    assert by_statement[CAROUSEL]["status"] == "single_source"
    assert by_statement[OLD]["status"] == "outdated"
    invented = by_statement["Invented claim that the page never makes."]
    assert invented["status"] == "unverified"
    assert invented["verified_source_count"] == 0
    assert all(not e["quote_verified"] for e in invented["evidence"])

    # Traceability: every claim has evidence; every verified quote is really at its offsets in the stored text.
    async with system_session() as db:
        rows = (
            await db.execute(
                select(ResearchClaimSource, ResearchSource).join(
                    ResearchSource, ResearchSource.id == ResearchClaimSource.source_id
                )
            )
        ).all()
    assert all(c["evidence"] for c in claims)
    storage = get_storage()
    for ev, src in rows:
        if ev.quote_verified:
            body = (await storage.get(src.text_key)).decode()
            located = body[ev.char_start : ev.char_end]
            assert located.lower().split() == ev.verbatim_quote.lower().split()
        else:
            assert ev.verbatim_quote == FABRICATED
    verified = [e for c in claims for e in c["evidence"] if e["quote_verified"]]
    assert all(e["context_before"] is not None for e in verified)

    # Brief: validated references only, links only to stored sources, unverified claims labelled.
    brief = detail["brief"]
    assert brief["generated_by"] == "ai"
    ordinals = {c["ordinal"] for c in claims}
    unverified = {c["ordinal"] for c in claims if c["status"] == "unverified"}
    for section in ("key_findings", "perspectives", "arguments", "content_angles"):
        for item in brief["content"][section]:
            assert set(item["claim_ids"]) <= ordinals - unverified
    assert brief["content"]["dropped_items"] >= 1  # the finding citing claim 999
    markdown = brief["markdown"]
    links = re.findall(r"\]\(<([^>]+)>\)", markdown)
    fetched_urls = {s["final_url"] or s["url"] for s in sources if s["fetch_status"] == "fetched"}
    assert links and set(links) <= fetched_urls
    assert "](http://evil" not in markdown
    assert "## Unverified (do not use as fact)" in markdown
    assert "Invented claim that the page never makes." in markdown.split("## Unverified")[1]
    # Unverified claims were never offered to the synthesis model.
    assert research_env.writer.synthesis_prompt is not None
    assert "Invented claim" not in research_env.writer.synthesis_prompt
    # Hidden text in the pages never reached the model.
    assert research_env.writer.calls.count("extract_claims") == 6

    async with system_session() as db:
        usage = (await db.scalars(select(AiUsage).where(AiUsage.task == "web_search"))).all()
    assert len(usage) == len(queries)
    assert all(u.search_calls == 1 and u.provider == "tavily" for u in usage)


async def test_synthesis_failure_falls_back_to_an_honest_deterministic_brief(
    make_account, research_env: ResearchEnv
) -> None:  # type: ignore[no-untyped-def]
    research_env.writer.fail_tasks.add("research_synthesis")
    alice = await make_account("alice-fallback@example.com")
    created = await start(alice)
    await run_jobs()
    detail = (await alice.client.get(f"{API}/research/{created['id']}", headers=alice.headers)).json()
    assert detail["status"] == "completed"
    brief = detail["brief"]
    assert brief["generated_by"] == "deterministic"
    assert brief["fallback_reason"].startswith("ai_error")
    assert "without AI synthesis" in brief["markdown"]
    claims = await _claims(alice, created["id"])
    citable = {c["ordinal"] for c in claims if c["status"] != "unverified"}
    for item in brief["content"]["key_findings"]:
        assert set(item["claim_ids"]) <= citable


async def test_plan_failure_uses_the_users_own_words(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    research_env.writer.fail_tasks.add("research_plan")
    alice = await make_account("alice-plan@example.com")
    created = await start(alice, depth="quick", questions=["What do buyers read?"])
    await run_jobs()
    detail = (await alice.client.get(f"{API}/research/{created['id']}", headers=alice.headers)).json()
    assert detail["status"] == "completed"
    assert detail["query_plan"]["source"] == "fallback"
    assert [q["query"] for q in detail["query_plan"]["queries"]][:2] == [
        "LinkedIn content and B2B buying",
        "What do buyers read?",
    ]


async def test_search_rejection_fails_the_run_with_a_clear_message(make_account, research_env: ResearchEnv) -> None:  # type: ignore[no-untyped-def]
    research_env.search.fail = True
    alice = await make_account("alice-searchfail@example.com")
    created = await start(alice)
    assert await run_jobs() == [("research.run", "failed")]
    detail = (await alice.client.get(f"{API}/research/{created['id']}", headers=alice.headers)).json()
    assert detail["status"] == "failed"
    assert detail["error_code"] == "search_auth"
    assert len(research_env.search.queries) == 1  # stops after the key is rejected
    assert detail["brief"] is None


async def test_extraction_outage_is_retryable_and_leaves_no_partial_rows(
    make_account, research_env: ResearchEnv
) -> None:  # type: ignore[no-untyped-def]
    research_env.writer.fail_tasks.add("extract_claims")
    alice = await make_account("alice-outage@example.com")
    created = await start(alice)
    await run_jobs()
    async with system_session() as db:
        job = await db.scalar(select(BackgroundJob).where(BackgroundJob.type == "research.run"))
        assert job is not None and job.status == "retrying"
        session = await db.get(ResearchSession, uuid.UUID(created["id"]))
        assert session is not None and session.error_code == "analysis_unavailable"

    # A retry starts clean: earlier sources and stored objects are removed before the run begins again.
    research_env.writer.fail_tasks.clear()
    async with system_session() as db:
        first_keys = [
            k
            for pair in (await db.execute(select(ResearchSource.snapshot_key, ResearchSource.text_key))).all()
            for k in pair
            if k
        ]
        job = await db.scalar(select(BackgroundJob).where(BackgroundJob.type == "research.run"))
        assert job is not None
        job.status = "pending"
        job.next_attempt_at = None
    await run_jobs()
    detail = (await alice.client.get(f"{API}/research/{created['id']}", headers=alice.headers)).json()
    assert detail["status"] == "completed"
    storage = get_storage()
    assert first_keys
    for key in first_keys:
        with pytest.raises(Exception):  # noqa: B017, PT011 - any "missing object" error proves deletion
            await storage.get(key)
