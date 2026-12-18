"""Workflow F (critique and refine) and the review-only runs: layered review, targeted refinement under the diff
guard, versioning, and honest degradation when the critic or refiner cannot help."""

from __future__ import annotations

from sqlalchemy import select, update

from app.core.db import system_session
from app.domain.generation.pipeline import STEPS
from app.models import BackgroundJob
from app.models.content import DraftVersion, GenerationStep
from app.models.evaluation import EvaluationFinding, WritingEvaluation
from tests.generation_support import API, GenerationEnv, generate
from tests.mastery_support import seed
from tests.resource_support import run_jobs


async def _generated(account, **body):  # type: ignore[no-untyped-def]
    started = await generate(account, mode="analytical", **body)
    assert ("generation.run", "succeeded") in await run_jobs(limit=5)
    run = (await account.client.get(f"{API}/content/runs/{started['run']['id']}")).json()
    assert run["status"] == "completed", run
    return run


async def _versions(account, draft_id: str) -> list[dict]:  # type: ignore[no-untyped-def]
    return (await account.client.get(f"{API}/content/{draft_id}/versions")).json()


async def test_generate_reviews_then_refines_with_targeted_edits(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("critic-alice@example.com")
    run = await _generated(alice)
    assert [s["step_key"] for s in run["steps"]] == list(STEPS)
    steps = {s["step_key"]: s for s in run["steps"]}
    assert steps["critique"]["status"] == "completed" and steps["critique"]["cost_usd"] != "0"
    assert steps["refine"]["status"] == "completed"

    versions = await _versions(alice, run["draft_id"])
    assert [(v["version_number"], v["origin"]) for v in versions][-2:] in (
        [(1, "ai_generate"), (2, "ai_refine")],
        [(2, "ai_refine"), (1, "ai_generate")],
    )
    draft = (await alice.client.get(f"{API}/content/{run['draft_id']}")).json()
    v2 = draft["current_version"]
    assert v2["origin"] == "ai_refine" and v2["version_number"] == 2
    text = v2["text"]
    assert "Here's the thing" not in text and "Plain and simple" not in text
    assert "A study proves founders always win" not in text
    # Untouched sentences are kept word for word.
    assert text.startswith("Most B2B brands post from the wrong account.")
    assert "Move one budget line from the brand page to the founder's voice this quarter." in text

    v1 = next(v for v in versions if v["version_number"] == 1)
    first = (await alice.client.get(f"{API}/content/{run['draft_id']}/evaluation?version_id={v1['id']}")).json()
    evaluation = first["evaluation"]
    assert evaluation["revision_status"] == "revise_required"  # the uncited "study proves" claim blocks
    types = {f["type"] for f in evaluation["findings"]}
    assert {"ai_cliche", "unsupported_claim", "criterion"} <= types
    assert evaluation["result"]["critic_available"] is True
    assert evaluation["result"]["unlocated_quotes"] == 1  # the critic quoted a sentence that is not in the draft
    cliche = next(f for f in evaluation["findings"] if f["type"] == "ai_cliche")
    assert cliche["resolved_in_version_id"] == v2["id"]
    assert cliche["excerpt"] and cliche["span_start"] is not None

    second = (await alice.client.get(f"{API}/content/{run['draft_id']}/evaluation")).json()["evaluation"]
    assert second["draft_version_id"] == v2["id"]
    assert not any(f["blocking"] for f in second["findings"] if f["verdict"] in ("fail", "needs_work"))
    assert second["revision_status"] in ("ready", "revise_recommended")
    # The refiner was asked about the issues only, once, and its bogus edit was reported, not applied.
    assert gen_env.writer.refine_calls == 1
    refine_out = await _step_output(run["id"], "refine")
    assert refine_out["cycles"][0]["accepted"] and refine_out["cycles"][0]["edits_rejected"] == 1
    assert refine_out["cycles"][0]["outside_ratio"] <= 0.05


async def _step_output(run_id: str, key: str) -> dict:
    async with system_session() as db:
        step = await db.scalar(
            select(GenerationStep).where(GenerationStep.run_id == run_id, GenerationStep.step_key == key)
        )
        assert step is not None
        return dict(step.output or {})


async def test_diff_guard_retries_strictly_then_accepts(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("critic-sprawl-once@example.com")
    gen_env.writer.refine_mode = "sprawl_once"
    run = await _generated(alice)
    assert gen_env.writer.refine_calls == 2
    assert "changed too much text" in gen_env.writer.prompts["refine"][1]
    draft = (await alice.client.get(f"{API}/content/{run['draft_id']}")).json()
    assert draft["current_version"]["origin"] == "ai_refine"
    assert draft["current_version"]["text"].startswith("Most B2B brands post from the wrong account.")


async def test_diff_guard_rejects_a_rewrite_and_keeps_the_original(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("critic-sprawl@example.com")
    gen_env.writer.refine_mode = "sprawl"
    run = await _generated(alice)
    assert gen_env.writer.refine_calls == 2
    versions = await _versions(alice, run["draft_id"])
    assert [v["origin"] for v in versions] == ["ai_generate"]
    out = await _step_output(run["id"], "refine")
    assert out["stopped"] == "changed_too_much"
    assert out["cycles"][0]["accepted"] is False


async def test_worse_refinement_stays_in_history_and_best_version_is_current(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("critic-worse@example.com")
    gen_env.writer.refine_mode = "worse"
    run = await _generated(alice)
    versions = await _versions(alice, run["draft_id"])
    assert sorted(v["origin"] for v in versions) == ["ai_generate", "ai_refine"]
    draft = (await alice.client.get(f"{API}/content/{run['draft_id']}")).json()
    assert draft["current_version"]["origin"] == "ai_generate"
    run = (await alice.client.get(f"{API}/content/runs/{run['id']}")).json()
    assert any("did not improve" in w for w in run["warnings"])
    assert (await _step_output(run["id"], "refine"))["stopped"] == "no_improvement"


async def test_unusable_critic_output_keeps_the_automatic_checks(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("critic-bad-json@example.com")
    gen_env.writer.bad_json_tasks = {"critique"}
    run = await _generated(alice, max_refinement_cycles=0)
    assert any("critic model could not review" in w for w in run["warnings"])
    evaluation = (await alice.client.get(f"{API}/content/{run['draft_id']}/evaluation")).json()["evaluation"]
    assert evaluation["critic_available"] is False and evaluation["result"]["critic_error"]
    assert {"ai_cliche", "unsupported_claim"} <= {f["type"] for f in evaluation["findings"]}
    assert evaluation["revision_status"] == "revise_required"
    assert "refine" not in {s["step_key"] for s in run["steps"]}


async def test_critic_outage_retries_then_finishes_with_automatic_checks(  # type: ignore[no-untyped-def]
    make_account, gen_env: GenerationEnv
) -> None:
    await seed()
    alice = await make_account("critic-outage@example.com")
    gen_env.writer.fail_tasks = {"critique"}
    started = await generate(alice, mode="analytical", max_refinement_cycles=0)
    assert ("generation.run", "retrying") in await run_jobs(limit=3)
    run = (await alice.client.get(f"{API}/content/runs/{started['run']['id']}")).json()
    async with system_session() as db:
        await db.execute(
            update(BackgroundJob)
            .where(BackgroundJob.id == run["job_id"])
            .values(status="pending", next_attempt_at=None)
        )
    assert ("generation.run", "succeeded") in await run_jobs(limit=3)  # last attempt: no second retry
    run = (await alice.client.get(f"{API}/content/runs/{started['run']['id']}")).json()
    assert run["status"] == "completed"
    assert any("critic model could not review" in w for w in run["warnings"])
    assert len(gen_env.writer.prompts.get("draft", [])) == 1  # the draft was not written twice
    evaluation = (await alice.client.get(f"{API}/content/{run['draft_id']}/evaluation")).json()["evaluation"]
    assert evaluation["critic_available"] is False
    assert "unsupported_claim" in {f["type"] for f in evaluation["findings"]}


async def test_review_and_improve_runs_on_an_existing_draft(make_account, gen_env: GenerationEnv) -> None:  # type: ignore[no-untyped-def]
    await seed()
    alice = await make_account("critic-review@example.com")
    run = await _generated(alice, max_refinement_cycles=0)
    draft_id = run["draft_id"]
    assert len(await _versions(alice, draft_id)) == 1

    r = await alice.client.post(f"{API}/content/{draft_id}/review", json={"refine": False}, headers=alice.headers)
    assert r.status_code == 202, r.text
    review = r.json()
    assert review["run"]["kind"] == "evaluate_only" and review["run"]["draft_id"] == draft_id
    assert ("generation.run", "succeeded") in await run_jobs(limit=3)
    detail = (await alice.client.get(f"{API}/content/runs/{review['run']['id']}")).json()
    assert detail["status"] == "completed" and [s["step_key"] for s in detail["steps"]] == ["critique"]
    async with system_session() as db:
        count = len(list(await db.scalars(select(WritingEvaluation))))
    assert count == 2  # one from generation, one from this review

    r = await alice.client.post(
        f"{API}/content/{draft_id}/review", json={"refine": True, "max_refinement_cycles": 2}, headers=alice.headers
    )
    assert r.status_code == 202, r.text
    improve = r.json()
    assert improve["run"]["kind"] == "refine"
    # A second review of the same draft is refused while this one is queued.
    busy = await alice.client.post(f"{API}/content/{draft_id}/review", json={"refine": False}, headers=alice.headers)
    assert busy.status_code == 409 and busy.json()["code"] == "draft_busy"
    assert ("generation.run", "succeeded") in await run_jobs(limit=3)
    detail = (await alice.client.get(f"{API}/content/runs/{improve['run']['id']}")).json()
    assert detail["status"] == "completed", detail
    # The improve run reuses the latest review of the version instead of paying for another.
    assert [s["step_key"] for s in detail["steps"]] == ["critique", "refine"]
    assert len(gen_env.writer.prompts["critique"]) == 3  # generation, review, re-review of the refined version
    versions = await _versions(alice, draft_id)
    assert sorted(v["origin"] for v in versions) == ["ai_generate", "ai_refine"]
    async with system_session() as db:
        refined = await db.scalar(select(DraftVersion).where(DraftVersion.origin == "ai_refine"))
        assert refined is not None and str(refined.generation_run_id) == improve["run"]["id"]
        resolved = list(
            await db.scalars(select(EvaluationFinding).where(EvaluationFinding.resolved_in_version_id == refined.id))
        )
    assert resolved

    # Only the current version can be improved.
    v1 = next(v for v in versions if v["origin"] == "ai_generate")
    r = await alice.client.post(
        f"{API}/content/{draft_id}/review", json={"refine": True, "version_id": v1["id"]}, headers=alice.headers
    )
    assert r.status_code == 422 and r.json()["code"] == "not_current_version"
