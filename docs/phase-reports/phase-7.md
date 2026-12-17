# Phase 7 report: Critic, refinement and learning

**Date:** 17 December 2026 · **Branch:** `phase-7-critic` (stacked on `phase-6-orchestrator`, PR #6, which is stacked on PRs #5 to #1; none are merged yet) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 7, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md).

## 1. Summary

Phase 7 makes drafts **editor-grade**. Every draft is now reviewed in layers, improved by small targeted edits that cannot quietly rewrite the rest, and kept in a version history where a worse result can never replace a better one. The user's own edits and ratings are captured, and when the same edit keeps recurring it becomes a **proposal**. The Writing DNA changes only when the user approves one.

The project rule still holds: the model proposes, code decides. The editor model judges quality against the mode's rubric, but code decides the final status (the model can only make it stricter), where each problem is in the text, whether an edit is allowed, which version is kept, and whether anything is learned.

| Area | What exists now |
|---|---|
| Data | Migration `0007`: `writing_evaluations` (one review of one version: status, the full result JSON, critic model, whether the critic was available), `evaluation_findings` (one problem or criterion each, with source, type, verdict, severity, blocking flag, character span, excerpt, explanation, direction and the version that later fixed it), `user_feedback` (ratings, thumbs, notes, responses to findings, edit diffs) and `learning_events` (proposals with status, evidence, the decision, and the resulting preference and DNA version). One open proposal per pattern is enforced by a partial unique index. All four tables have FORCE row-level security. |
| Layer 1: automatic checks | Code only, no AI cost. **Stock phrases and patterns** (an original lexicon of AI clichés plus patterns such as "it's not just X, it's Y"); **banned phrases** from the user's Writing DNA rules (blocking); **repetition** (the same four-word run with two content words, repeated sentence openers); **monotony** (uniform sentence length); **formatting** (hashtags, emoji density, exclamation marks); **length** against the mode's output format (±15%). Each finding carries an exact span. |
| Layer 2: claim check | Code only. A sentence that states a percentage, amount, multiplier, date, notable number, quotation or attribution ("a study shows") **without a citation** is a blocking `unsupported_claim`. A marker that names no source of this draft is a blocking `unknown_citation`. A cited sentence whose numbers do not appear in its cited claim or passage is a blocking `citation_mismatch`. A source since deleted or no longer permitted is flagged. Evidence is read through the `critic_evidence` permission. |
| Layer 3: voice check | Code only. Compares the draft's stylometry with the user's **consistent** Writing DNA measures (tolerance: the larger of 2 standard deviations, 25% of the mean or a floor), skipping excluded traits and length counts. Status: no profile, consistent, minor deviations (up to 2) or drift. |
| Layer 4: rubric critic | `critique` task (critic model, structured output). It sees the mode's rubric, the request, the style brief, the code findings and the draft as delimited, escaped data. Code validates its output: unknown criteria and verdicts are dropped, every quote must be found in the draft (unfound quotes are counted, not trusted), a fail on a "must pass" criterion blocks, and criteria it skipped are recorded as `not_assessed`. The result has no numeric score, only verdicts, strengths, weaknesses and directions. |
| Decision | `revise_required` if anything blocks, `revise_recommended` if any criterion or non-trivial check fails, otherwise `ready`. The critic can raise this, never lower it. If the critic is unavailable (outage on the last attempt, or unusable output), the review still completes with the code layers and says so. |
| Refinement | `refine` task (writer model). Only failing, fixable findings go into a plan; each located problem is expanded to its sentence. The model returns **find/replace edits**, not a rewrite. Code applies an edit only if its `find` text occurs exactly once and does not overlap another edit. **Diff guard:** if the edits change more than 5% of the text outside the flagged sentences (25% when an issue has no location), the result is rejected and the model is asked once more under a stricter instruction; a second violation stops refinement and keeps the original. Citation markers are re-checked in code. |
| Versioning | An accepted refinement is saved as a new `ai_refine` version (parent, run and note recorded, references carried), then reviewed again by all layers. Findings that disappeared are marked as fixed in that version. Up to 3 rounds; each must strictly improve the score (blocking problems, then failing criteria, then other problems) or refinement stops. If a round made things worse, it stays in history but the **best version stays current**, with a warning. |
| Runs | Generation now has 12 steps (`critique`, `refine` after `draft`); `max_refinement_cycles` defaults to 1 (0 to 3). Two new run kinds act on an existing draft: `evaluate_only` (**Check again**) and `refine` (**Improve with AI**, current version only; it reuses the latest review of that version instead of paying for another). Both are resumable, metered per step, audited and count toward the run quotas; a draft cannot have two active runs. Cost estimates now include review and refinement. |
| Feedback | `POST /content/{id}/feedback`: a 1–5 rating, thumbs up/down, a note, or agree/dismiss on a specific finding (which must belong to that draft). Stored per version; never changes the Writing DNA by itself. |
| Learning (individual) | When the user saves an edit **over an AI-written version**, code stores a diff summary: formatting counts before and after, length, and short deleted or replaced phrases (shared words at either end are trimmed, so "Here's the thing: it" → "It" counts as deleting "here's the thing"). Across the latest edit of the last 10 drafts, a pattern seen in **3 or more drafts and at least 60% of the drafts where it could happen** becomes a proposal: remove emoji, hashtags, em dashes or exclamation marks; keep drafts shorter (to the median length); never use a phrase. Proposals are deterministic (no model call). |
| Approval | `POST /learning/{id}/approve` adds the rule as a preference with `source = learned_approved` and creates a **new Writing DNA version** (`trigger = learning`) that carries the current observations forward and records which proposal produced it. `reject` is final: a rejected or applied pattern is never proposed again. Both are audited. The rules editor shows learned rules marked "(learned)"; removing one there removes it. |
| Provenance fix | Resource excerpts in provenance are now shown only while the resource still allows drafting in the run's scope (Phase 6 checked deletion only, contrary to its report). Revoking permission hides the excerpt; the reference stays. |
| API | `GET /content/{id}/evaluation?version_id=` (latest review, findings with the user's response, rating and thumbs), `POST /content/{id}/review` (202), `POST /content/{id}/feedback`, `GET /learning`, `POST /learning/{id}/approve`, `POST /learning/{id}/reject`. Saving a version now returns any new `learning_proposals`. |
| UI | Draft page: a **Review** card with status, voice, overall assessment, strengths and weaknesses, rubric verdicts with directions, every problem highlighted in the text and listed with its excerpt, suggestion, Agree/Dismiss, and "Fixed in a later version" badges; **Check again** and **Improve with AI** (1–3 rounds) with a live progress notice; rating, thumbs and notes. Versions: **Changes** shows a word-level diff from the parent version; viewing an older version shows its own review. A notice links to proposals after an edit triggers one. Run page labels the two new steps. New **Writing DNA → Learning** page to approve or reject proposals; the DNA version list labels learning versions. |

## 2. Test and check results (run on 17 December 2026)

All results below were produced in this session, after the last code change.

| Check | Result |
|---|---|
| Backend tests (`pytest`, full suite) | **408 passed**, 2 deselected (live-provider tests that need API keys) |
| New Phase 7 tests | 39. Unit (26): sentence spans, quote location, each detector, clean text with no findings, each claim-check outcome, voice with and without a profile and with excluded traits, critic parsing (quote location, unknown keys, bad JSON, blocking criteria, `not_assessed`), the rule that the critic cannot relax the decision, plan building, applying edits, the diff guard, ambiguous and invalid edits, scoring order, edit summaries and proposal thresholds. Critic validation set (2, below). Integration (7): generate → review → refine with untouched sentences kept word for word and fixed findings marked; strict retry after a guard violation; rejection of a rewrite; a worse refinement kept in history with the better version current; unusable critic output; a critic outage that retries and then finishes on the code layers without rewriting the draft; review-only and improve runs on an existing draft (reuse of the review, busy draft, current-version rule). API (4): Workflow G end to end (proposals only after 3 drafts, no change before approval, approval creates the preference and a `learning` DNA version with its observations, re-approval refused, the rules editor keeps or removes learned rules, rejection and approval are never re-proposed); edits over user versions are not learned from; ratings, thumbs, notes and finding responses (latest wins, other drafts' findings refused, nothing touches the DNA); isolation of review, feedback and learning between workspaces. |
| Critic validation set | `tests/evaluation/golden_set.json`, original texts: 11 seeded defects (fabricated statistic, amount and quote; miscited number; invented marker; cliché; "not just X" pattern; banned phrase; hashtag spam; voice drift; repeated phrase) and 6 clean texts (opinion, cited statistic, cited multiplier, story, list, question close). **Recall 11/11; false positives 0/6** on the code layers. |
| `ruff check`, `ruff format --check` | Clean |
| `mypy app` | No issues (125 files) |
| Alembic | Upgrade, downgrade to 0006 and re-upgrade are clean; `alembic check` reports no drift |
| Frontend `lint`, `typecheck` | Clean |
| Frontend tests (`vitest`) | **59 passed** (3 new: problem ordering, highlight spans, word diff) |
| Frontend `build` | Succeeds; new `/dna/learning` route |
| Browser walkthrough (Playwright, real API and web app, test fake model through a throwaway launcher) | Three drafts were generated through the full pipeline. The run page showed the review and improve steps. The draft page showed the Review card (4 rubric rows, highlighted problems), version 1's review with 5 "Fixed in a later version" badges, and the Changes diff between versions 1 and 2. A rating of 4 was saved. **Check again** queued a review, which ran and was reported as finished. The same edit saved on all three drafts produced, on the third save, the notice linking to Learning; the proposal was approved there and appeared as "(learned)" in the rules editor. It was also visible that an earlier approved rule ("this quarter") made later drafts `revise_required`, which is the intended effect. No page errors. The walkthrough found one bug, fixed and re-verified: save notices were lost because the editor remounts on a new version. |

## 3. Acceptance criteria (ROADMAP Phase 7 exit, Workflows F and G)

| Criterion | Status | Evidence |
|---|---|---|
| Detectors, voice check, claim check, rubric critic | Met | `app/domain/evaluation/`; unit and integration tests |
| Refinement with diff guard and versioning | Met | Guard, strict retry, rejection and best-version tests |
| Feedback capture, learning proposals, approvals | Met | Workflow G API test; Learning page walkthrough |
| **Workflow F** (generate → critique → refine → compare versions) | Met | Integration tests and walkthrough |
| **Workflow G** (edit → proposal → approve → new DNA version) | Met | `test_repeated_edits_propose_and_approval_creates_a_learning_version` |
| **Critic evaluation targets met** | **Partly met** | Code layers: 100% recall, 0 false positives on the validation set. The model critic's agreement with human reviewers needs a live model and reviewers (§4.1). |
| **Refinements improve failing criteria without damaging passing ones** | Met, by construction and test | Edits outside flagged sentences are capped at 5%; a round that does not strictly improve the score is not kept; tests check untouched sentences verbatim |
| **Profile changes only via approved learning events** | Met | Feedback and proposals never write preferences or DNA versions (asserted); only `approve` does |

## 4. Incomplete work, limitations and decisions taken

1. **No live AI call was made.** No `ANTHROPIC_API_KEY` is configured here. The critic and refiner were tested with a fake model that follows the real interfaces. To complete the critic target: run 30 to 50 real drafts, have two reviewers judge them against the same rubric, and measure agreement with the critic and how often refinement fixes what it targets. Watch prompt quality and token use on the first live runs.
2. **The claim check is conservative and code-only.** It catches numbers, quotations and attribution phrases; it does not use a model to find softer factual assertions ("most founders now post daily"). That would add cost to every review and was left out.
3. **Re-review after a refinement runs every layer, including the critic**, not only the affected criteria. Simpler and more reliable; it costs one extra critic call per round (included in estimates).
4. **Refine and review runs count toward the monthly run quota**, as they call models. The quota now counts all run kinds.
5. **Learning is from edits only, individual scope.** Ratings, notes and finding responses are stored but do not create proposals yet. Workspace-level and global learning are not implemented. Proposals are created when an edit is saved, not by a periodic job.
6. **"Mark as representative" is not implemented.** Adding an AI-assisted draft to Writing DNA samples conflicts with the Phase 3 rule that only the user's own writing is analysed; it needs an owner decision.
7. **Removing a learned rule does not create a new DNA version**; the rule list is updated as for any edited rule. The learning version history still shows when it was added.
8. **Original walkthrough artefacts** (launcher, job runner, screenshots) live in `/tmp` and are not committed.

## 5. Configuration added

| Variable | Default | Meaning |
|---|---|---|
| `REFINE_UNTOUCHED_CHANGE_MAX` | `0.05` | Share of text outside flagged sentences a refinement may change |
| `REFINE_UNANCHORED_CHANGE_MAX` | `0.25` | The same when an issue has no exact location |
| `LEARNING_MIN_OCCURRENCES` | `3` | Drafts in which an edit must recur before it is proposed |
| `LEARNING_MIN_SHARE` | `0.6` | Share of eligible recent drafts in which it must recur |
| `LEARNING_WINDOW` | `10` | Recent edited drafts compared |

The AI tasks used (`critique`, `refine`) were already configured in `config/ai_tasks.yaml`.

## 6. Files

**Backend, new:** `app/models/evaluation.py`; `migrations/versions/20261216_0007_evaluation_and_learning.py`; `app/domain/evaluation/{__init__,findings,detectors,claims,voice,critic,refine,service}.py`; `app/domain/learning/{__init__,diffs,service}.py`; `app/api/v1/learning.py`; `tests/unit/test_evaluation.py`; `tests/unit/test_learning_diffs.py`; `tests/evaluation/{__init__.py,golden_set.json,test_critic_golden_set.py}`; `tests/integration/test_critic_refine.py`; `tests/api/test_feedback_learning_api.py`.

**Backend, changed:** `app/domain/generation/pipeline.py` (critique and refine steps, review-only runs), `app/domain/generation/service.py` (review runs, cost estimates, quota counting, provenance permission check), `app/api/v1/content.py` (evaluation, review, feedback; learning proposals on save), `app/domain/dna/service.py` (rule saving keeps learned rules without duplicates), `app/core/config.py`, `app/main.py`, `app/models/__init__.py`, `tests/generation_support.py`, `tests/api/test_content_api.py`, `tests/integration/test_generation_pipeline.py`, `.env.example`.

**Frontend, new:** `src/components/studio/review-panel.tsx`, `src/app/(app)/dna/learning/page.tsx`.

**Frontend, changed:** `src/lib/content.ts` (types, labels, highlight and diff helpers, hooks), `src/lib/content.test.ts`, `src/app/(app)/studio/drafts/[id]/page.tsx`, `src/components/dna/dna-nav.tsx`, `src/app/(app)/dna/settings/page.tsx`, `src/app/(app)/dna/versions/page.tsx`, `openapi.json`, `src/lib/api/schema.d.ts`.

**Docs:** this report, `README.md`, `docs/ROADMAP.md`.
