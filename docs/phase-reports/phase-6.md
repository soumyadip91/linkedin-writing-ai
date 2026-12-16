# Phase 6 report: Orchestrator and generation

**Date:** 16 December 2026 · **Branch:** `phase-6-orchestrator` (stacked on `phase-5-research`, PR #5, which is stacked on PRs #4, #3, #2 and #1; none are merged yet) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 6, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md).

## 1. Summary

Phase 6 connects the four knowledge systems built so far into one drafting pipeline and gives it a user interface, the **Writing Studio**. A user describes what they want to write. The orchestrator works out the intent, picks a writing mode, gathers material from four separate sources within a token budget, plans angles and structure, and streams the draft. It then checks every citation marker in code and saves a versioned draft whose provenance panel shows exactly what was used and what it cost.

The rule from Phase 5 holds: the model proposes, code decides. The model writes; code decides which sources it may see, which markers are real, and what is recorded as provenance.

| Area | What exists now |
|---|---|
| Runs and steps | `generation_runs` holds one request: intent, mode choice, angles, budget report, warnings, status, cost and tokens. `generation_steps` holds one row per step with model, tokens, cost (summed from `ai_usage` by job and step), latency, attempts and error code. Steps store ids, counts and hashes, not copied text. |
| Ten resumable steps | `intent → mode → knowledge → style → exemplars → resources → research → context → plan → draft`, on the `ai` queue (900 s limit). A completed step is skipped when a run is retried, so a failure in the draft step does not repeat earlier AI calls. A run fails only after its final attempt. |
| Intent and mode | `classify_intent` (fast model, structured output) returns the topic, objective, audience, tone, key points, research need and a suggested mode. Code validates the mode against the active modes. If the call fails or its output is unusable, a keyword heuristic is used and the run records this. A mode chosen by the user always wins. `POST /content/recommend-mode` gives the same recommendation before a run (8 s timeout, otherwise the heuristic). |
| Four separate sources | **Professional knowledge**: the mode's required skills plus retrieved items, published versions only. **Writing DNA**: the effective profile compiled into a style brief with banned phrases, plus up to three of the user's own samples as voice examples. **Resources**: passages through the Phase 2 retrieval gateway with `generation_context` permissions, re-checked when the passages are loaded. **Research**: verified claims (supported first, then single-source) from a completed session, each with its first verified quote. Each source sits in its own delimited block with its own instruction: knowledge shapes structure, DNA shapes voice, and only research claims (`[C1]`) and resource passages (`[R1]`) may supply facts. |
| Context budget | Eight slots (instructions and mode, editorial rules, style brief, examples, knowledge, research, resources, request) total 16,200 tokens; long formats double them. Required items go first, then by priority. Above the 24,000-token ceiling, material is dropped in a fixed order (resources, research, examples, knowledge), and every drop is recorded with its reason. The report is shown on the run and in provenance. |
| Planning | `idea_development` (writer model) proposes up to three angles, each with thesis, hook, arguments, counterargument and sections that name their evidence. Code drops angles without a thesis or sections and removes evidence markers that do not exist. With **Let me choose the angle**, the run pauses as `awaiting_angle` until the user picks one. |
| Streamed drafting | `draft` (writer model, server-side fallback). The Anthropic adapter now streams: text deltas are batched (about 80 characters or 0.25 s) into `token` events on the job's SSE channel and appended to a Redis key so a page opened mid-run catches up. If the provider switches to its fallback model mid-stream, a `token_reset` event clears the partial text, and only the text after the last fallback block is kept. Cancellation is checked while streaming. |
| Citations | After drafting, code normalises `[C1, R2]` to `[C1][R2]`, removes any marker that does not name a source block that was given to the model (and warns), and records the sentence spans each marker supports. References are stored per version: knowledge versions (restricted delete), research claims (with a snapshot of the statement and status when used) and resource passages (marker, purpose, span, score; no text copy). |
| Research chaining | **Research first, then write** starts a Phase 5 session and parks the run as `waiting_research`. The research job resumes waiting runs when it finishes, fails or is cancelled. If research fails, the draft is still written without it and says so. Opening the run also resumes it, in case the event was lost. |
| Drafts and versions | A draft has versions with origin (`ai_generate`, `ai_refine` reserved for Phase 7, `user_edit`, `restore`), Tiptap-compatible JSON, plain text and word count. Saving an edit requires the base version id, and a stale base returns `409 version_conflict`, so concurrent edits are never silently overwritten. Restore creates a new version and carries its references. Markers a user deletes lose their reference; markers a user types without a source are reported as unreferenced. |
| Provenance | `GET /content/{draft_id}/provenance?version_id=` returns separate sections: run (mode and why, intent, budget, warnings, per-step model and cost), Writing DNA (profile version, applied traits, example samples, noting deleted ones), knowledge, research claims (status when used and now, with sources and quotes) and resources (title, heading, page, excerpt read live and only if still permitted). |
| Projects | `content_projects` group drafts. The `selected_projects` resource permission scope, disabled in Phase 2, now works: a resource limited to chosen projects is retrieved only for runs in those projects. |
| Cost and quotas | `GET /content/status` shows the typical and maximum cost for each format before starting; `POST /content/generate` returns both. Limits: `GENERATION_MAX_ACTIVE_RUNS` (3) at once and `GENERATION_MAX_RUNS_PER_MONTH` (200) per workspace, 30 starts per hour per user, and the existing per-request cost ceiling on every model call. |
| Isolation | All nine new tables carry `workspace_id` with FORCE row-level security, and the automatic RLS test covers them. Ids from another workspace return 404 on every endpoint. |
| API | `/content`: `status`, `modes`, `recommend-mode`, projects CRUD, `generate` (202), `history`, `runs/{id}` (with steps, budget and partial text), `runs/{id}/select-angle`, `runs/{id}/cancel`, `drafts`, `{draft_id}` get/patch/delete, `versions` list/get/save/restore, `provenance`, `export?format=linkedin_text|markdown`. Starting, choosing, cancelling, editing, restoring and deleting are audited. |
| Writing Studio UI | `/studio`: availability, request form (format, mode with **Recommend**, audience, objective, tone, notes, project, research: none, a completed session or research first; angle choice), cost estimate and quota, drafts, projects, history. `/studio/runs/{id}`: status, mode and why, warnings, live streamed text, angle chooser, step table with model, cost and time, context budget, cancel. `/studio/drafts/{id}`: editable title and text, save as a version with a note, conflict message, copy for LinkedIn (markers removed), Markdown download, mark final, version list with view and restore, and the provenance panel where marker chips jump to their source. Resource permissions now offer **Only selected projects** with project checkboxes. |
| Blind comparison harness | `app/scripts/blind_compare.py` writes, for each request in a JSON file, the full-pipeline draft and a plain single-prompt draft from the same model and length guidance, markers removed, in random A/B order (`sheet.md`), with the hidden key in `key.json`. |

## 2. Test and check results (run on 16 December 2026)

All results below were produced in this session.

| Check | Result |
|---|---|
| Backend tests (`pytest`, full suite) | **369 passed**, 2 deselected (live-provider tests that need API keys). Run after the last backend change. |
| New generation tests | 29 in total. Pipeline (7): a full run that uses all four sources, checks that each source sits only in its own block, that the invented marker is removed, that provenance matches what was given to the model, that per-step cost equals the `ai_usage` rows, that the budget is reported and that streamed text equals the saved draft; a draft-step failure that resumes without repeating completed steps; angle choice; research chained before the draft; failed research still producing a labelled draft; intent fallback plus a mid-stream fallback reset; RLS isolation of every generation table. API (7): 503 without a key; AI and heuristic mode recommendation; projects CRUD and isolation; request validation (unknown mode, project, research session, unfinished research); active and monthly quotas and cancel; versions, edit conflict, restore, unreferenced markers and both exports; the `selected_projects` scope. Unit (15): budgets, slot fitting, ceiling drop order, trimming, citations, plan and intent parsing, heuristic mode, delimiter escaping, length hints, document conversion, and the adapter's streaming and fallback handling. |
| `ruff check`, `ruff format --check` | Clean |
| `mypy app` | No issues (112 files) |
| Alembic | Upgrade, downgrade to 0005 and re-upgrade are clean; `alembic check` reports no drift |
| Frontend `lint`, `typecheck` | Clean |
| Frontend tests (`vitest`) | **56 passed** (11 new in `content.test.ts`) |
| Frontend `build` | Succeeds; new `/studio`, `/studio/runs/[id]` and `/studio/drafts/[id]` routes |
| Browser walkthrough (Playwright, real API and web app) | With no key configured, the Studio says drafting is unavailable and shows no form. One run was then executed on the local development database through the real pipeline with the test fake model (a throwaway script, not committed). The run page showed all ten steps completed with model, cost and time, the warning that one invented citation marker was removed, and the context budget. The draft page showed the provenance panel (16 knowledge items, no DNA profile yet, no research or resources). Editing and saving created version 2 ("Your edit"), restoring version 1 created version 3 with the original text, and the LinkedIn export contained no markers. No page errors. |
| Blind comparison harness | Smoke-tested with the fake model on two requests: it wrote `sheet.md` and `key.json` with markers removed from both drafts. **Not run live** (see §4.1). |

## 3. Acceptance criteria (ROADMAP Phase 6 exit, Workflow E)

| Criterion | Status | Evidence |
|---|---|---|
| Generation runs and steps | Met | Models, migration 0006, pipeline tests |
| Intent and mode | Met | AI with validated output and a recorded heuristic fallback; tested |
| Context assembly and budgeting | Met | Unit tests for slots and ceiling; budget report in the run and provenance |
| PWM, DNA, RIN and RI retrieval | Met | All four in `test_draft_uses_all_four_systems_without_mixing_and_provenance_is_exact` |
| Ideas and structure | Met | Angles validated in code; angle choice tested |
| Streamed drafting | Met | SSE `token` and `token_reset` events, Redis catch-up; streaming tested at adapter and pipeline level |
| Citations | Met | Unknown markers removed and reported; spans stored |
| Provenance | Met | Endpoint and panel; contents checked against the model's actual input in tests |
| Writing Studio core UI | Met | Three routes; walkthrough |
| Cost precheck and quotas | Met | Estimates before start; quota tests |
| **Drafts use all four sources without mixing** | Met | Each source in its own delimited block with its own role; only `[C]` and `[R]` blocks may supply facts; examples are labelled voice-only; asserted in the pipeline test |
| **Provenance panel accurate** | Met | Provenance is built from stored references written in the same transaction as the version; the test compares it with the prompt |
| **Per-step cost recorded** | Met | Each step's cost and tokens are summed from `ai_usage` rows tagged with its job and step key; the test checks the totals |
| **First blind quality comparison run** | **Not met yet** | The harness is ready but needs live AI and human reviewers. See §4.1. |

## 4. Incomplete work, limitations and decisions taken

1. **No live AI call was made, so the blind comparison has not run.** No `ANTHROPIC_API_KEY` is configured here. All AI behaviour was tested with a fake model that follows the real interfaces, including streaming and fallback. To complete the exit criterion: publish the seed knowledge, build a Writing DNA profile, then run `blind_compare` on 10 to 20 real requests and have two or three reviewers judge `sheet.md` without the key. **Watch the first live runs** for prompt quality, real token use against the estimates, and streaming through the proxy.
2. **The editor is a plain text area.** Drafts are stored as Tiptap-compatible JSON so a rich editor can be added without migrating data, but formatting is not edited in the UI yet. Marker chips render in the version view and the provenance panel, not inside the text area.
3. **Critique and refinement are Phase 7.** `max_refinement_cycles` is accepted and stored but not used, and `ai_refine` versions are not produced yet.
4. **Exports are LinkedIn text and Markdown.** Word export is deferred to Phase 8.
5. **Cost estimates are model-price arithmetic over typical token counts**, not measurements. They will be calibrated from the first live runs.
6. **Live streaming catches up from the poll.** If the page opens mid-draft, text shows from the 1.5-second poll until the stream and the saved partial text line up. A stream that cannot connect falls back to polling silently.
7. **Resource text is not copied into references.** Provenance reads excerpts live, so a deleted resource, or one whose permission no longer allows generation, shows as unavailable instead of leaking its text.
8. **Exemplars are chosen by keyword overlap when embeddings are not configured**, and by semantic similarity when they are.

## 5. Configuration added

| Variable | Default | Meaning |
|---|---|---|
| `GENERATION_MAX_RUNS_PER_MONTH` | `200` | Drafts per workspace per calendar month |
| `GENERATION_MAX_ACTIVE_RUNS` | `3` | Drafts running at once per workspace |
| `GENERATION_INPUT_TARGET_TOKENS` | `16000` | Target context size for one draft |
| `GENERATION_INPUT_CEILING_TOKENS` | `24000` | Hard ceiling; material above it is dropped in a fixed order |
| `GENERATION_EXEMPLARS` | `3` | Writing samples used as voice examples |
| `GENERATION_RESOURCE_PASSAGES` | `10` | Resource passages considered |
| `GENERATION_KNOWLEDGE_ITEMS` | `8` | Retrieved knowledge items (on top of the mode's required skills) |
| `GENERATION_RESEARCH_CLAIMS` | `12` | Verified research claims considered |

The AI tasks used (`classify_intent`, `idea_development`, `draft`) were already configured in `config/ai_tasks.yaml`.

## 6. Files

**Backend, new:** `app/models/content.py`; `migrations/versions/20261216_0006_generation.py`; `app/domain/generation/{__init__,budget,citations,prompts,intent,plan,context,service,pipeline}.py`; `app/api/v1/content.py`; `app/scripts/blind_compare.py`; `tests/generation_support.py`; `tests/unit/test_generation_units.py`; `tests/integration/test_generation_pipeline.py`; `tests/api/test_content_api.py`.

**Backend, changed:** `app/ai/types.py` (`StreamSink`), `app/ai/metering.py` (stream pass-through), `app/ai/providers/anthropic_provider.py` (streaming, fallback-aware final text), `app/core/config.py`, `app/domain/research/pipeline.py` (resumes waiting runs), `app/domain/resources/{search,service}.py` and `app/api/v1/resources.py` (`selected_projects` scope), `app/main.py`, `app/models/__init__.py`, `app/workers/tasks.py`, `tests/conftest.py`, `tests/api/test_resources_api.py`, `.env.example`.

**Frontend, new:** `src/lib/content.ts`, `src/lib/content.test.ts`, `src/components/studio/budget-table.tsx`, `src/app/(app)/studio/page.tsx`, `src/app/(app)/studio/runs/[id]/page.tsx`, `src/app/(app)/studio/drafts/[id]/page.tsx`.

**Frontend, changed:** `src/components/app-shell.tsx` (Studio nav), `src/app/(app)/resources/[id]/page.tsx` (project-scoped permissions), `openapi.json`, `src/lib/api/schema.d.ts` (regenerated).

**Docs:** this report, `README.md` (status and Writing Studio setup), `docs/ROADMAP.md` (Phase 6 implemented).
