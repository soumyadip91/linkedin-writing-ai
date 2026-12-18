# Phase 3 report: Writing DNA

**Date:** 15 December 2026 · **Branch:** `phase-3-writing-dna` (stacked on `phase-2-resources`, PR #2, which is stacked on PR #1; neither is merged yet) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 3, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md).

## 1. Summary

Phase 3 delivers Writing DNA, a persistent profile of how the user writes. The profile is learned only from samples the user wrote. Every observation cites the user's own words or measurements. The user can confirm, correct or reject each observation, and every analysis is kept as an immutable version.

| Area | What exists now |
|---|---|
| Corpus separation | DNA reads only `writing_examples`. A resource reaches DNA only when the user explicitly imports one that is a confirmed `personal_writing_sample`. Resource text never leaks in otherwise. |
| Samples | Paste text, upload up to 10 files at once (PDF, DOCX, Markdown, text; the same hardened parsers and upload checks as Phase 2), or import a personal-writing resource. Each sample records its content type, authorship (`me`, `co_written`, `ai_assisted`), topic and date. Duplicates are refused (content hash). A per-workspace quota allows 500 samples. |
| Authorship | AI-assisted samples are stored but never analysed. A database CHECK constraint enforces this, as well as the code. |
| Quote masking | Block quotes, quotations of 6 or more words, attributed quotes and reposts are detected and excluded from every analysis. The sample viewer highlights them. |
| Stylometry (deterministic) | Sentence and paragraph length, vocabulary diversity (MTLD), Flesch–Kincaid grade, passive voice, contractions, first and second person, questions, emoji, hashtags, punctuation habits, line breaks, lists, headings, styled text, opening and closing types, and recurring 2–4 word expressions. All are computed on the user's own text only. |
| Aggregation and classification | Each measured feature is classified across samples as `consistent`, `topic_specific` (by content type, η² ≥ 0.5), `occasional` or `uncertain`. "Consistent" needs at least 5 samples, or a unanimous result across at least 3. Support counts, classification and confidence are always computed in code, never by the model. |
| AI analysis | A per-sample pass (fast model) reads voice, editorial habits, thinking patterns, positions and likely slips. A synthesis pass (writer model) merges them over a fixed vocabulary of 17 keys. Both use JSON-schema structured outputs and are validated again in code. Per-sample results are cached by prompt version, model and text. |
| Evidence validation | Every quote the model proposes must be an exact (normalised) substring of the user's own text, outside quoted spans. It is mapped back to character offsets; anything else is dropped. A final `verify_evidence` gate re-checks every stored quote before a version is saved, and the version records the evidence-validity ratio. |
| Profile status | `insufficient` (fewer than 3 samples or 800 words): not applied. `provisional`: only high-confidence or user-confirmed observations are applied. `established` (8 or more samples, 3,000 or more words, and 2 or more content types, or the "I only write one kind of content" setting): fully applied. |
| Versions | Each analysis creates an immutable version: observations, stylometry, sample list, model information and quality metrics. A database trigger rejects updates. Versions can be viewed and compared (status, samples, observations added, removed and changed, and measurements that moved). |
| Corrections | Accept, reject or edit any observation, with an optional reason, or undo the change. Overrides are keyed by observation key, so they carry over to future versions. Rejected observations are never applied. |
| Rules | Banned phrases, formatting rules, content rules and other preferences. They always apply, even when the profile is insufficient, and are never dropped from the brief. |
| Compiled brief | The effective profile (version + overrides + rules) is compiled into a brief of about 1,500 tokens for later generation. Lower-priority observations are dropped first and listed as omitted; hard constraints are never dropped. |
| Test | Writes a practice draft with the current profile and reports which observations it applied and any banned-phrase violations. Runs as a background job; nothing is saved as a draft. |
| Export and delete | Export as JSON or Markdown. Delete everything (samples, files, versions, corrections, rules) after password re-authentication. Resources are not affected. Both are audited. |
| Frontend | A Writing DNA section with four tabs: Profile (status, progress towards the next status, analyse button with live progress, observations by layer with evidence and corrections, brief, positions), Samples (paste, multi-file upload, list with include/exclude, representative flag, delete, sample viewer with quote highlighting, uploaded files), Versions (list, read-only view, compare), and Rules, test and data. The resource detail page offers "Use as writing sample" for confirmed personal-writing resources. |

**Processing flow.** A sample is stored, then `dna.process_sample` (ingest queue) masks quotes, computes stylometry and indexes passages. Analysis runs as `dna.analyze` (ai queue, 30-minute timeout): stylometry aggregation, then per-sample AI analysis with bounded concurrency, then synthesis, evidence validation, the final evidence gate and the version write. The profile polls its analysis state, and a stale state left by a crashed worker is healed on read.

## 2. Test and check results (run on 15 December 2026)

All results below were produced in this session.

| Check | Result |
|---|---|
| Backend tests (`pytest`, full suite) | **257 passed**, 2 deselected (live-provider tests that need API keys) |
| New DNA tests | 48: 32 unit (`test_dna_core.py`), 9 integration (`test_dna_pipeline.py`), 6 API (`test_dna_api.py`), 1 structured-output adapter test |
| `ruff check`, `ruff format --check` | Clean |
| `mypy app` | No issues (81 files) |
| Alembic | Upgrade, downgrade to 0002 and re-upgrade are clean; `alembic check` reports no drift |
| Frontend `lint`, `typecheck` | Clean |
| Frontend tests (`vitest`) | **33 passed** (6 new: DNA helpers and the observation card) |
| Frontend `next build` | Succeeds; `/dna`, `/dna/samples`, `/dna/versions` and `/dna/settings` are built |

**What the tests prove.** Quotes the model invents, quotes from text attributed to someone else, and quotes shorter than the minimum are all rejected. Support and classification come from code even when the model claims otherwise. AI-assisted samples never reach analysis. Versions and observations cannot be updated. Overrides carry over to a new version. Provisional profiles apply only high-confidence or confirmed observations. Rules survive the brief budget. Another workspace's samples, versions and overrides are invisible (RLS). Deleting everything requires the password. The AI path is exercised with a fake provider that returns both valid and invented evidence.

**Browser walkthrough** (Playwright against `next start`, the API and a Celery worker, no AI keys):
1. Registered and signed in, opened Writing DNA from the main navigation, pasted a sample in the UI, and added five more through the same API.
2. A sample with a quoted line showed it highlighted and reported "1 quoted passage ignored".
3. With four samples (611 words), Analyse was correctly disabled. With six samples (887 words), analysis produced Version 1, `provisional`, with 24 measured observations, of which 14 were applied. The AI-not-configured notice was shown.
4. "Not me" on an observation persisted after reload, with its evidence quotes shown verbatim.
5. Versions listed Version 1 as "measured only (AI not configured)".
6. A banned phrase was saved, and the Markdown export contained it.

The walkthrough found three bugs, all fixed and re-verified:
- A varying measurement reported "Seen in 0 of 6 samples", because support was counted around a median that fell between the samples with and without the habit. Support for varying features now counts the samples that show the habit. A regression test was added.
- The rules form never showed "Saved.", because it remounted when the server's copy changed.
- Plural labels ("1 passages", "sample(s)").

## 3. Acceptance criteria (ROADMAP Phase 3 exit)

| Criterion | Status |
|---|---|
| Workflow A without generation-time application | Met. Samples go in, analysis runs, and the profile can be inspected, corrected and tested. Applying it during generation is Phase 6. |
| Profile persistent | Met. Stored in PostgreSQL under RLS. |
| Profile inspectable | Met. Every observation shows its evidence, support, classification, confidence and whether it is applied, and why not. |
| Profile correctable | Met. Accept, edit, reject and undo, carried across versions. |
| Profile versioned | Met. Immutable versions, with view and compare. |
| Evidence validity 100% | Met by construction. Nothing is stored unless the final gate finds it verbatim in the user's own text, and tests cover invented and attributed quotes. A live-model measurement needs an Anthropic key (see §4). |
| Design-partner feedback on observation accuracy | Not possible in this environment. It needs real users and real samples. |

## 4. Incomplete work, limitations and decisions taken

- **Live AI analysis was not run.** No Anthropic key is configured here. The AI layers are tested with a fake provider. With a key, run the two deselected live tests and one real analysis to record the real evidence-validity and cost figures.
- **Without a key,** analysis produces a measured-only version (`model_info.llm = "not_configured"`), and the UI says so. Voice, editorial and thinking layers appear once a key is set and the user analyses again.
- **Deviations from the blueprint, all within the approved decisions:**
  - "Formatting" was added as its own layer, separate from structure, so measurable habits (emoji, hashtags, line breaks) are presented apart from layout.
  - Recurring expressions use within-sentence n-grams that recur across samples, instead of log-odds against a reference corpus, because no licensed reference corpus is bundled.
  - AI-assisted samples are excluded from analysis entirely (stricter than down-weighting).
- **Deferred to later phases:** learning proposals from edits and feedback (Phase 7); applying the brief during generation and the stylometric voice check (Phases 6 and 7).
- **Positions** are extracted and shown with quote and date. Using them in drafts is off by default and only takes effect in Phase 6.
- **Test drafts** need an Anthropic key. Without one, the panel says testing is unavailable.

## 5. Configuration added

All new settings are listed in `backend/.env.example`:

- `DNA_SAMPLE_MAX_CHARS`, `DNA_MIN_SAMPLES`, `DNA_MIN_WORDS`, `DNA_ESTABLISHED_SAMPLES`, `DNA_ESTABLISHED_WORDS`, `DNA_MAX_SAMPLES_PER_ANALYSIS`, `DNA_ANALYSIS_CONCURRENCY`, `WORKSPACE_MAX_WRITING_SAMPLES`.
- A new AI task in `config/ai_tasks.yaml`: `dna_test` (writer model, medium effort). The analysis tasks use the existing registry entries.
- Rate limits: sample ingest 120 per hour, analysis 10 per hour, test 30 per hour, delete 5 per 15 minutes (fails closed).

## 6. Files

- **Backend:**
  - `app/models/dna.py`
  - migration `20261215_0003_writing_dna.py` (9 tables under RLS, immutability triggers)
  - `app/domain/dna/` (`text`, `quotes`, `stylometry`, `types`, `aggregate`, `analysis`, `brief`, `service`, `pipeline`)
  - `app/api/v1/dna.py`
  - structured outputs in `app/ai/types.py`, `app/ai/metering.py` and `app/ai/providers/anthropic_provider.py`
  - DNA settings in `app/core/config.py`
  - `config/ai_tasks.yaml`
  - tests: `tests/unit/test_dna_core.py`, `tests/integration/test_dna_pipeline.py`, `tests/api/test_dna_api.py`, `tests/dna_support.py`
- **Frontend:**
  - `src/lib/dna.ts` and its tests
  - `src/components/dna/*`
  - `src/app/(app)/dna/**`
  - "Use as writing sample" on the resource detail page
  - Writing DNA in the main navigation
  - `Input` now forwards refs
  - regenerated `openapi.json` and `schema.d.ts`
- **Docs:** `README.md`, `docs/ROADMAP.md`, `backend/.env.example`, this report.
