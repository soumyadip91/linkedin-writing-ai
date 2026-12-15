# Phase 4 report: Professional Writing Mastery

**Date:** 15 December 2026 · **Branch:** `phase-4-professional-mastery` (stacked on `phase-3-writing-dna`, PR #3, which is stacked on PR #2 and PR #1; none are merged yet) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 4, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md).

## 1. Summary

Phase 4 delivers Professional Writing Mastery (PWM): a global, admin-governed knowledge base of writing craft. Writing modes and their rubrics are stored as data. A review and approval workflow governs every change. Knowledge goes live only through a publication that passes a retrieval regression test. The Skill Manager is where administrators run all of it.

| Area | What exists now |
|---|---|
| Separation | PWM tables have no workspace column and no foreign key to user content, so a user's samples, resources or feedback can never become global knowledge. Writes happen only through admin endpoints. Nothing a user does changes PWM. |
| Taxonomy | The 10 domains from the brief (Copywriting, Storytelling, Thought Leadership, Persuasive Writing, Business Writing, Content Strategy, Brand Communication, Educational Writing, Creative Writing, LinkedIn-Specific Writing) and 66 skills. Administrators can add domains and skills. |
| Knowledge items | Each item has a key, domain and skill, kind (principle, framework, example, editorial rule, research finding, rubric criterion, anti-pattern), priority, and versions. Each version holds the title, principle, explanation, application, examples, limitations, source, source type, applicable modes and content types, and validation status. |
| Versioning | Versions move through draft → in review → approved or rejected. Approving a version supersedes the previous approved one. A database trigger freezes a version's content once it leaves draft, so every edit after that is a new version. |
| Approval | `mastery.write` lets an account create, edit and submit. `mastery.approve` lets it approve, reject (a note is required), retire, reinstate and publish. When more than one account can approve, nobody can approve their own version. The API checks permissions against the database on every request, not only against the token, so revoking a role takes effect immediately. Every change is audited. |
| Rights gate (D-12) | Only original writing may stand without a source. Anything else must cite a registered source with a rights record: evidence of at least 10 characters, plus a licence URL for licensed and Creative Commons sources. The source's rights must match the version's source type. Research findings always need a source. The rule is enforced in code and by database CHECK constraints. A cited source cannot be deleted, and its rights cannot be changed. |
| Modes and rubrics | 10 modes as data: thought leadership, educational, storytelling, persuasive copywriting, founder communication, analytical, personal branding, editorial, creative, marketing and growth. Each mode has a purpose, audience, objectives, techniques, structures, editorial requirements, output format, and required and optional skills. Each mode has its own rubric with categorical criteria, some of them blocking. Edits bump the version number, and the history is in the audit log. |
| Seed corpus | Original writing only (D-12): 96 knowledge items, 10 modes with rubrics, and 14 golden queries. `seed_mastery` is idempotent. Seeded items arrive **in review** with no author, so none of them is used until the owner reviews, approves and publishes them. |
| Publishing | A publication captures the current approved version of every non-retired item as one chunk. It embeds the chunks when Voyage is configured, then runs the golden queries against both the candidate and the live publication. It goes live only if mean recall@k is at least `MASTERY_MIN_RECALL` (0.6) and has not fallen more than `MASTERY_REGRESSION_TOLERANCE` (0.05) below the live publication. Otherwise it is **blocked**, the live publication keeps serving, and the report lists each query that got worse. Only one publication can be live, enforced by a partial unique index. A publish that fails, or whose job dies, is marked failed. |
| Retrieval | Retrieval searches only the live publication by default. It has two parts. First, structured selection: each of the mode's required skills contributes its top items by priority (2 per skill by default). Second, hybrid search: PostgreSQL full-text search (all terms first, then any term) plus pgvector cosine search, fused with Reciprocal Rank Fusion. Results are filtered by mode and content type. Every hit carries the reasons it was selected. |
| Skill Manager UI | Only accounts with `mastery.write` see it, and the API enforces this independently. It has these tabs: Knowledge (overview, filters, search, pagination), Review queue (bulk approve), item page (read, propose a change, submit, approve or reject with a note, retire or reinstate, version history), Domains and skills, Modes and rubrics (editors), Sources (rights register), Publish (publish, regression report per query, golden-query management), and Retrieval test. The retrieval test console takes a query, mode, content type and k, and can run against a blocked or superseded publication. It returns the hits with their reasons and ranks, plus the mode brief and rubric. |
| Admin CLIs | `grant_role` grants or revokes a platform role and is audited. No HTTP endpoint can grant platform roles. `seed_mastery` imports the seed corpus. |
| `/auth/me` | Now also returns `permissions`, which the UI uses for navigation. |

## 2. Test and check results (run on 15 December 2026)

All results below were produced in this session.

| Check | Result |
|---|---|
| Backend tests (`pytest`, full suite) | **294 passed**, 2 deselected (live-provider tests that need API keys) |
| New PWM tests | 37 in total. Unit (13): chunk text, publish decision, per-query regressions, seed-corpus consistency, and a guard against YAML values split by commas. Integration (12): seed import and idempotency; nothing retrievable before approval and publication; rights gate in code and in the database; source rights constraints; freeze trigger; edit, submit and approve superseding the old version; approver is not the author; reject, retire and reinstate; publish going live with explained hits; regression **blocking** a publication while the live one keeps serving; publish with embeddings (deterministic test double) using semantic search; a failed publication marked failed. API (12): 7 admin endpoints return 403 to a normal user, an unverified admin is refused, users see only approved knowledge, an admin end-to-end flow, mode and rubric versioning, and source rights rules. |
| `ruff check`, `ruff format --check` | Clean |
| `mypy app` | No issues (90 files) |
| Alembic | Upgrade, downgrade to 0003 and re-upgrade are clean; `alembic check` reports no drift |
| Frontend `lint`, `typecheck` | Clean |
| Frontend tests (`vitest`) | **39 passed** (6 new in `mastery.test.ts`) |
| Frontend `build` | Succeeds; 9 new `/skills` routes |
| Golden set on the seed corpus (keyword only) | Mean recall@k **0.93** over 14 queries. 12 are at 100%; two are at 50%. "How do I open a LinkedIn post…" misses `copywriting.hook-specific-tension`, and "Remove jargon…" misses `business-writing.corporate-cliche`. Both are no-mode queries, where keyword search alone does not rank the second item into the top k. |
| Browser walkthrough (Playwright, real API, worker and web app) | Granted admin with the CLI → 96 items in review → bulk-approved 96 → published (publication 1 live, recall 93% over 14 queries) → retrieval test for a thought-leadership request returned the mode's required items (arguable thesis, steelman, original angle, argument chain, …) with reasons, plus search matches and the mode's rubric → proposed a change to "Bottom line up front", submitted and approved it (v2 approved, v1 superseded) → saved a mode as version 2 → registered an owned source. |

**Defect found and fixed by the walkthrough.** Rubric names showed as "Clear" instead of "Clear, arguable thesis". In the seed's inline YAML mappings, an unquoted comma had silently split 23 values (16 skill descriptions and 7 rubric texts) into stray keys, with no parse error. The inline mappings are now written with quoted values, and a unit test fails if any seed value is split like this again.

## 3. Acceptance criteria (ROADMAP Phase 4 exit, Workflow C)

| Criterion | Status | Evidence |
|---|---|---|
| Domains, skills, items and versions schema | Met | Migration `0004`; freeze trigger, rights constraints and one-live-publication index tested |
| Admin CRUD with approval workflow | Met | API and service tests; walkthrough edit → submit → approve |
| Seed corpus import (original content, D-12) | Met, with a content caveat | 96 original items. The owner's review is pending (see §4). |
| Modes and rubrics as data | Met | 10 modes and 10 rubrics in tables, editable and versioned |
| Chunk, embed and publish with a regression test | Met | `test_publish_activates…`, `test_publish_with_embeddings…` |
| Retrieval test console | Met | `/skills/test`, tested end to end |
| Skill Manager UI | Met | 9 routes, walkthrough |
| **Correct principles retrieved for golden requests** | Met | 93% mean recall keyword-only; required-skill items always present for moded requests |
| **Publish blocked on regression** | Met | `test_regression_blocks_publication_and_active_one_keeps_serving` |

## 4. Incomplete work, limitations and decisions taken

1. **The seed corpus needs the owner's review (D-12).** It has 96 items, below the 150–300 target in the blueprint. The writing is original and deliberately conservative, but it has not been reviewed by a domain expert. Nothing is live until you approve it. Growing the corpus is content work that runs in parallel with the next phases.
2. **There are no research-finding items.** Each one needs a registered source with a rights record, and none has been registered. The importer refuses to seed this kind.
3. **Retrieval is keyword-only until Voyage is configured.** With `VOYAGE_API_KEY`, publishing embeds the chunks and retrieval becomes hybrid. That path is tested with a deterministic test double. **A live embedding run was not performed in this session.**
4. **Modes are edited in place with a version number.** Earlier versions are not stored as rows. Who changed what, and when, is in the audit log. Rubrics work the same way.
5. **Retiring knowledge takes effect at the next successful publish.** If retiring items makes recall fall, that publish is blocked. In that case, review the golden queries that expect those items as well.
6. **Recall counts the mode's required items as well as the top-k search results.** This matches what generation will receive.
7. **Usage by generation is not wired yet.** Phase 6 will call `retrieve()` and the mode or rubric records when drafting and critiquing. "Monitor quality" is covered by publication reports; usage analytics follow with generation.
8. **Approver independence is relative.** The approver-is-not-the-author rule applies only when two or more accounts can approve. A single owner can approve their own work, and the audit log records it.

## 5. Configuration added

| Variable | Default | Meaning |
|---|---|---|
| `MASTERY_MIN_RECALL` | `0.6` | A publication is blocked below this mean recall@k |
| `MASTERY_REGRESSION_TOLERANCE` | `0.05` | Largest allowed drop against the live publication |
| `MASTERY_STRUCTURED_PER_SKILL` | `2` | Items each required skill of a mode always contributes |

New commands: `uv run python -m app.scripts.grant_role --email … --role admin [--revoke]` and `uv run python -m app.scripts.seed_mastery`.

## 6. Files

**Backend, new:** `app/models/mastery.py`; `migrations/versions/20261215_0004_professional_mastery.py`; `app/intelligence/professional_mastery/{__init__,service,retrieval,publish,seeding}.py`; `app/intelligence/professional_mastery/seed/{taxonomy,modes,golden}.yaml` and `seed/knowledge/*.yaml` (10 files); `app/api/v1/mastery.py`; `app/scripts/{grant_role,seed_mastery}.py`; `tests/mastery_support.py`; `tests/unit/test_mastery_units.py`; `tests/integration/test_mastery.py`; `tests/api/test_mastery_api.py`.

**Backend, changed:** `app/api/deps.py` (`require_permission`), `app/api/v1/auth.py` and `app/schemas/auth.py` (`permissions` on `/me`), `app/core/config.py`, `app/main.py`, `app/models/__init__.py`, `app/workers/tasks.py`, `.env.example`.

**Frontend, new:** `src/lib/mastery.ts`, `src/lib/mastery.test.ts`, `src/components/skills/{skills-nav,knowledge-table,version-form}.tsx`, and `src/app/(app)/skills/` (layout, knowledge, review, items/new, items/[id], taxonomy, modes, sources, publish, test).

**Frontend, changed:** `src/components/app-shell.tsx` (Skill Manager nav for administrators), `openapi.json`, `src/lib/api/schema.d.ts` (regenerated).

**Docs:** this report, `README.md` (status and Skill Manager setup), `docs/ROADMAP.md` (Phase 4 implemented).
