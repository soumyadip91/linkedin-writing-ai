"""Generation pipeline (Workflow E): four sources kept apart, provenance, per-step cost, streaming, resume."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select, update

from app.core.db import system_session
from app.core.redis import get_redis
from app.domain.generation.pipeline import STEPS, partial_key
from app.models import AiUsage, BackgroundJob
from app.models.content import GenerationRun, GenerationStep
from tests.dna_support import seed_samples
from tests.generation_support import API, INVENTED_MARKER, GenerationEnv, generate
from tests.mastery_support import approve_all, make_admin, seed
from tests.resource_support import run_jobs

LAUNCH_NOTE = (
    "Launch retrospective for the founder content programme. When our founder posted weekly about customer "
    "problems, inbound demo requests from B2B buyers doubled within one quarter. Buyers told sales they had read "
    "the founder's LinkedIn posts before the first call. Company page posts in the same period drew little response."
)


async def _publish_knowledge(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    r = await admin.client.post(f"{API}/mastery/publish", headers=admin.headers)
    assert r.status_code == 202, r.text
    assert ("mastery.publish", "succeeded") in await run_jobs(limit=5)


async def _profile(account) -> None:  # type: ignore[no-untyped-def]
    await seed_samples(account)
    await run_jobs(limit=30)
    r = await account.client.post(f"{API}/dna/analyze", headers=account.headers)
    assert r.status_code == 202, r.text
    assert ("dna.analyze", "succeeded") in await run_jobs(limit=20)


async def _resource(account, body: str = LAUNCH_NOTE, title: str = "Founder content retrospective") -> str:  # type: ignore[no-untyped-def]
    r = await account.client.post(
        f"{API}/resources/notes", json={"title": title, "body": body}, headers=account.headers
    )
    assert r.status_code == 201, r.text
    rid = r.json()["resource"]["id"] if "resource" in r.json() else r.json()["id"]
    await run_jobs(limit=10)
    r = await account.client.patch(
        f"{API}/resources/{rid}", json={"usage_classifications": ["brand_knowledge"]}, headers=account.headers
    )
    assert r.status_code == 200, r.text
    assert "generation_context" in r.json()["permission"]["allowed_systems"]
    return rid


async def _research(account) -> str:  # type: ignore[no-untyped-def]
    r = await account.client.post(
        f"{API}/research",
        json={"topic": "LinkedIn content and B2B buying", "depth": "standard"},
        headers=account.headers,
    )
    assert r.status_code == 202, r.text
    await run_jobs(limit=10)
    sid = r.json()["id"]
    detail = (await account.client.get(f"{API}/research/{sid}")).json()
    assert detail["status"] == "completed", detail
    return sid


async def _run(account, run_id: str) -> dict:  # type: ignore[no-untyped-def]
    r = await account.client.get(f"{API}/content/runs/{run_id}")
    assert r.status_code == 200, r.text
    return r.json()


async def test_draft_uses_all_four_systems_without_mixing_and_provenance_is_exact(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await _publish_knowledge(make_account)
    alice = await make_account("gen-alice@example.com")
    await _profile(alice)
    resource_id = await _resource(alice)
    session_id = await _research(alice)

    started = await generate(alice, research={"session_id": session_id})
    assert started["estimated_cost_usd"] and Decimal(started["max_cost_usd"]) >= Decimal(started["estimated_cost_usd"])
    assert started["quota_remaining"] >= 0
    done = await run_jobs(limit=5)
    assert ("generation.run", "succeeded") in done, done
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "completed", run
    assert run["mode_selection"]["slug"] == "analytical" and run["mode_selection"]["source"] == "recommended"
    assert [s["step_key"] for s in run["steps"]] == list(STEPS)
    assert all(s["status"] == "completed" for s in run["steps"])

    # Separation in the prompt: research claims and resource passages are distinct, labelled, untrusted blocks;
    # exemplars are voice-only blocks; only claims with verified quotes are offered.
    prompt = gen_env.writer.prompts["draft"][0]
    assert (
        'kind="research_claim" status="supported"' in prompt or 'kind="research_claim" status="single_source"' in prompt
    )
    assert 'kind="resource" trust="untrusted"' in prompt and "<exemplar" in prompt
    assert "<knowledge>" in prompt and "<style_brief>" in prompt
    assert "Invented claim that the page never makes" not in prompt
    assert 'status="unverified"' not in prompt and 'status="conflicting"' not in prompt
    assert "never copy their sentences, topics or facts" in gen_env.writer.systems["draft"][0]

    draft = (await alice.client.get(f"{API}/content/{run['draft_id']}")).json()
    text = draft["current_version"]["text"]
    assert "[C1]" in text and "[R1]" in text
    assert f"[{INVENTED_MARKER}]" not in text  # a marker naming no evidence block is removed
    assert any("citation marker" in w for w in run["warnings"])
    assert draft["current_version"]["markers"] == ["C1", "R1"]

    prov = (await alice.client.get(f"{API}/content/{draft['id']}/provenance")).json()
    assert prov["writing_dna"]["version_id"] and prov["writing_dna"]["status"] == "established"
    assert 2 <= len(prov["writing_dna"]["exemplars"]) <= 4
    assert prov["knowledge"] and {k["purpose"] for k in prov["knowledge"]} >= {"required_skill"}
    assert [c["marker"] for c in prov["research_claims"]] == ["C1"]
    claim = prov["research_claims"][0]
    assert claim["status_when_used"] in ("supported", "single_source") and claim["sources"]
    assert all(s["quote"] for s in claim["sources"])
    assert [r["marker"] for r in prov["resources"]] == ["R1"]
    assert prov["resources"][0]["resource_id"] == resource_id and "founder" in prov["resources"][0]["excerpt"]
    # Spans point at the sentence carrying the marker.
    span = claim["spans"][0]
    assert "[C1]" in text[span["start"] : span["end"]]

    # Per-step cost: each step's cost is the sum of its metered calls, and the run total is the sum of the steps.
    async with system_session() as db:
        steps = {
            s.step_key: s for s in await db.scalars(select(GenerationStep).where(GenerationStep.run_id == run["id"]))
        }
        usage_total = await db.scalar(
            select(func.sum(AiUsage.cost_usd)).where(AiUsage.job_id == run["job_id"], AiUsage.step_key.in_(STEPS))
        )
        draft_usage = await db.scalar(
            select(func.sum(AiUsage.cost_usd)).where(AiUsage.job_id == run["job_id"], AiUsage.step_key == "draft")
        )
    for key in ("intent", "plan", "draft"):
        assert steps[key].cost_usd > 0 and steps[key].model and steps[key].tokens["calls"] == 1
    assert steps["draft"].cost_usd == draft_usage
    assert sum(s.cost_usd for s in steps.values()) == usage_total == Decimal(run["cost_usd"])
    assert run["tokens_in"] > 0 and run["tokens_out"] > 0

    # Budget report: every slot reported, total within the ceiling.
    budget = run["budget"]
    assert set(budget["slots"]) == {
        "system",
        "editorial",
        "style",
        "exemplars",
        "knowledge",
        "research",
        "resources",
        "request",
    }
    assert budget["total_tokens"] <= budget["ceiling_tokens"]

    # Streaming: the partial text the browser sees is exactly what the model streamed.
    partial = await get_redis().get(partial_key(run["id"]))
    assert (partial.decode() if isinstance(partial, bytes) else partial) == "".join(gen_env.writer.streamed)

    # Revoking drafting permission hides the passage from provenance as well; the reference itself stays.
    r = await alice.client.patch(
        f"{API}/resources/{resource_id}",
        json={"permission": {"allowed_systems": ["critic_evidence"], "excluded_systems": ["generation_context"]}},
        headers=alice.headers,
    )
    assert r.status_code == 200, r.text
    prov = (await alice.client.get(f"{API}/content/{draft['id']}/provenance")).json()
    assert [r["marker"] for r in prov["resources"]] == ["R1"]
    assert prov["resources"][0]["excerpt"] is None and prov["resources"][0]["available"] is False


async def test_failed_draft_step_resumes_without_repeating_completed_steps(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("gen-resume@example.com")
    gen_env.writer.fail_tasks = {"draft"}
    started = await generate(alice, mode="educational")
    done = await run_jobs(limit=3)
    assert ("generation.run", "retrying") in done, done
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "running" and run["stage_message"] == "Retrying shortly"
    failed = {s["step_key"]: s for s in run["steps"]}["draft"]
    assert failed["status"] == "failed" and failed["error_code"] == "ai_unavailable"

    gen_env.writer.fail_tasks = set()
    async with system_session() as db:
        await db.execute(
            update(BackgroundJob)
            .where(BackgroundJob.id == run["job_id"])
            .values(status="pending", next_attempt_at=None)
        )
    assert ("generation.run", "succeeded") in await run_jobs(limit=3)
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "completed"
    assert len(gen_env.writer.prompts["classify_intent"]) == 1 and len(gen_env.writer.prompts["idea_development"]) == 1
    steps = {s["step_key"]: s for s in run["steps"]}
    assert steps["draft"]["status"] == "completed" and steps["draft"]["attempts"] == 2
    assert run["mode_selection"] == {
        "slug": "educational",
        "name": "Educational",
        "source": "user",
        "rationale": "Chosen by you.",
    }
    # With no research the draft carries no claim markers, and the prompt says not to state external facts.
    assert "Do not state statistics or external facts" in gen_env.writer.prompts["draft"][-1]


async def test_angles_first_pauses_for_a_choice_then_writes_the_chosen_angle(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("gen-angles@example.com")
    started = await generate(alice, angles_first=True)
    await run_jobs(limit=3)
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "awaiting_angle" and len(run["angles"]) == 3 and run["draft_id"] is None
    # Evidence ids the plan invented are dropped.
    assert all("R77" not in s["evidence"] for a in run["angles"] for s in a["sections"])

    r = await alice.client.post(
        f"{API}/content/runs/{run['id']}/select-angle", json={"index": 2}, headers=alice.headers
    )
    assert r.status_code == 200, r.text
    assert ("generation.run", "succeeded") in await run_jobs(limit=3)
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "completed" and run["selected_angle"] == 2
    assert "Angle: Angle 2" in gen_env.writer.prompts["draft"][0]
    assert len(gen_env.writer.prompts["idea_development"]) == 1
    draft = (await alice.client.get(f"{API}/content/{run['draft_id']}")).json()
    assert draft["title"] == "Angle 2"


async def test_new_research_runs_first_and_the_draft_waits_for_it(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("gen-chain@example.com")
    started = await generate(alice, research={"enabled": True, "depth": "quick"})
    assert started["run"]["status"] == "waiting_research" and started["job_id"] is None
    assert started["research_job_id"]
    done = await run_jobs(limit=10)
    assert ("research.run", "succeeded") in done and ("generation.run", "succeeded") in done, done
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "completed" and run["research_status"] == "completed"
    assert "[C1]" in (await alice.client.get(f"{API}/content/{run['draft_id']}")).json()["current_version"]["text"]


async def test_failed_research_still_produces_an_honest_draft(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("gen-research-fail@example.com")
    gen_env.search.fail = True
    started = await generate(alice, research={"enabled": True})
    done = await run_jobs(limit=10)
    assert ("research.run", "failed") in done and ("generation.run", "succeeded") in done, done
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "completed"
    assert any("research did not complete" in w for w in run["warnings"])
    assert 'kind="research_claim"' not in gen_env.writer.prompts["draft"][0]


async def test_unreadable_intent_falls_back_and_mid_stream_fallback_discards_partial_text(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("gen-fallback@example.com")
    gen_env.writer.bad_json_tasks = {"classify_intent"}
    gen_env.writer.reset_mid_stream = True
    started = await generate(alice, topic="How to write a clear product update for customers")
    assert ("generation.run", "succeeded") in await run_jobs(limit=3)
    run = await _run(alice, started["run"]["id"])
    assert run["status"] == "completed"
    assert run["mode_selection"]["source"] == "fallback" and run["mode_selection"]["slug"] == "educational"
    partial = await get_redis().get(partial_key(run["id"]))
    text = partial.decode() if isinstance(partial, bytes) else partial
    assert "Refused partial text" not in text and text == "".join(gen_env.writer.streamed)


async def test_generation_rows_are_invisible_to_other_workspaces(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("gen-rls-a@example.com")
    bob = await make_account("gen-rls-b@example.com")
    started = await generate(alice)
    await run_jobs(limit=3)
    run = await _run(alice, started["run"]["id"])
    for path in (f"content/runs/{run['id']}", f"content/{run['draft_id']}", f"content/{run['draft_id']}/provenance"):
        assert (await bob.client.get(f"{API}/{path}")).status_code == 404, path
    assert (await bob.client.get(f"{API}/content/history")).json() == []
    assert (await bob.client.get(f"{API}/content/drafts")).json() == []
    async with system_session() as db:
        assert await db.scalar(select(func.count()).select_from(GenerationRun)) == 1
