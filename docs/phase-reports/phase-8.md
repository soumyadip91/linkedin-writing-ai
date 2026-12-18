# Phase 8 report: Complete web experience

**Date:** 18 December 2026 · **Branch:** `phase-8-web-experience` (stacked on `phase-7-critic`, PR #7, which is stacked on PRs #6 to #1; none are merged yet) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 8, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md).

## 1. Summary

Phase 8 turns the seven engines built so far into one product a person can find their way through. A new account lands on a **dashboard** that shows what to do next and where things stand. Everything the person has made is in one **Library**. **Settings** now covers writing defaults, usage against plan limits, a full **data export** and **account deletion**. Every page works on a 360 px phone, and an **accessibility pass** (WCAG 2.2 A and AA rules, checked with axe on every page) is enforced by a new **browser end-to-end suite** that walks through workflows A to H against the real API.

| Area | What exists now |
|---|---|
| Data | Migration `0008`: `data_exports` (status `queued`, `running`, `ready`, `failed`, `expired`; storage key, size, expiry; FORCE row-level security) and three writing-default columns on `user_profiles` (format, writing mode, audience). The audit-log trigger keeps rows append-only, with one narrow exception for deletion: it may blank the IP address and user agent, and nothing else, only when the purge job sets `app.audit_redact`. Deletes are still always refused. |
| Dashboard | `GET /dashboard` in one call: a **Get started** checklist (verify email, add samples, build the Writing DNA, add a resource (optional), write a first draft), each step linked; quick start (a topic goes straight to the Studio); recent drafts and research; Writing DNA, resources (ready, processing, failed) and pending learning proposals; usage meters. Loading, error with retry, and empty states throughout. |
| Library | `GET /library`: drafts, projects and research briefs in one list, newest first, with search (title, and draft text), type, status (once a type is chosen) and date filters, validated dates, a live result count, pagination, empty states with next steps, and delete with an inline confirmation. Search treats `%` and `_` literally. |
| Settings | **Writing defaults** (format, mode, audience) pre-fill the Studio; the mode must be an active one. **Usage**: drafts and research runs this month, active runs, resources and storage against limits, plus AI calls, tokens and cost. **Export**: `POST /account/exports` builds a ZIP in the background (verified email required; one at a time; 3 a day; kept 7 days, then deleted by a daily job). **Delete account**: password plus typing DELETE. |
| Export contents | `README.md` (what is inside and anything left out), `account.json` (user, profile, workspace; no password hash or token hashes), every workspace table as JSON Lines (embeddings and search vectors left out, as they are derived), every draft version as Markdown, writing samples, research briefs, resource text and original files up to 500 MB. Only the caller's workspace is read, under its row-level security context. |
| Deletion | The request re-checks the password, marks the account `pending_deletion` (sign-in and every token stop at once), revokes every session, clears cookies, asks running jobs to stop and queues `account.purge`. The purge deletes stored files first (a storage failure retries), erases IP and user agent from the account's audit rows, then deletes the workspace (cascading to every workspace table) and the user. Audit records stay as the security trail. |
| Responsive layout | App shell: skip link, Library in the navigation, desktop navigation from 1024 px, a **Menu** button below that (expanded state announced, closes on navigation and on Escape, focus returns to the button), sign-out inside the menu. A global rule stops grid children from forcing sideways scrolling; this fixed Settings at 360 px, which overflowed by 576 px. |
| Accessibility | Muted text darkened from `#64748b` to `#475569` for contrast; links inside text are underlined; research citation buttons now have names that start with their visible label (WCAG 2.5.3, found by axe). Status messages use `role=status` or `alert`, meters are labelled progress bars, the onboarding checklist says "(done)" to screen readers. |
| End-to-end tests | Playwright (`frontend/e2e/`), 13 tests. The API runs with the same deterministic provider doubles as the backend tests, in its own database, with jobs run in-process; the web app is the production build. No external service is called. A new CI job runs it. See [DEVELOPMENT.md §3.5](../DEVELOPMENT.md). |

## 2. Test and check results (run on 18 December 2026)

All results below were produced in this session, after the last code change unless stated.

| Check | Result |
|---|---|
| Backend tests (`pytest`, full suite) | **422 passed**, 2 deselected (live-provider tests that need API keys) |
| New Phase 8 backend tests | 14. API (7): writing defaults (invalid mode refused, blanks cleared); usage meters; Library (each filter, literal `%` and `_`, pagination, isolation between workspaces, delete); dashboard onboarding steps; export (ZIP contents, no duplicate names, two same-titled drafts, no other workspace's data, no password or token hashes, owner-only download, expiry deletes the file); export requires a verified email; deletion (wrong password and missing confirmation refused, `/me` returns 401 at once, sign-in refused, purge removes every workspace row except the scrubbed audit trail, the user and the stored files, another account untouched). Security (7): the audit log refuses six kinds of change and allows only the redaction. |
| End-to-end (Playwright, Chromium) | **13 passed**, both against running servers and in a clean CI-style run where Playwright starts both servers (`CI=1 pnpm exec playwright test`, 1.1 min). The last code change (export file names) was covered by the backend test above; the E2E H test only checks that the download is a ZIP. |
| Accessibility (axe, WCAG 2.0/2.1/2.2 A and AA rule tags) | **No violations** on 3 public pages at 360 px; on 12 app pages (dashboard, Studio, Library, Writing DNA overview, samples, rules, versions, learning, Resources, resource search, Research, Settings) at 360 px and 1280 px; and on the resource, Skill Manager, writing modes, research brief, run, draft, review and learning pages reached in workflows B to G. No page scrolls sideways at 360 px. |
| `ruff check`, `ruff format --check` | Clean |
| `mypy app` | No issues (131 files) |
| Alembic | Upgrade, downgrade to 0007 and re-upgrade are clean; `alembic check` reports no drift |
| OpenAPI and generated types | Regenerated (120 paths); committed files match |
| Frontend `lint`, `typecheck` | Clean |
| Frontend tests (`vitest`) | **64 passed** (5 new: meter percentages and tones, byte formatting, Library query parameters, links per item type, status labels) |
| Frontend `build` | Succeeds; new `/library` route |

The E2E runs found and fixed five problems in the product, beyond test wording: Settings overflowed on phones; links inside text on the registration page failed the link-in-text rule; research citation buttons failed label-in-name; muted text was too light; and the export wrote some draft files twice, because ids are time-ordered (UUIDv7) and two drafts made within a minute shared the 8-character prefix used in folder names. Export paths now use the full id.

## 3. Acceptance criteria (ROADMAP Phase 8 exit)

| Criterion | Status | Evidence |
|---|---|---|
| Dashboard, Library, Settings (export, deletion, usage), onboarding | Met | API tests; E2E "dashboard shows onboarding" and H |
| Responsive layouts | Met | E2E: 15 pages at 360 px with no sideways scroll; mobile menu test |
| Empty, error and loading states everywhere | Met for the new pages; existing pages kept theirs | Dashboard, Library and Settings sections each have all three; walkthrough in E2E |
| **Every visible control works** | Met for the controls on the paths A to H walk; not every control on every page is exercised | 13 E2E tests use the real buttons, links, menus and forms |
| **WCAG 2.2 AA checks pass** | **Met for automated checks**; a manual screen-reader pass is still due | axe: no violations (above). Keyboard: skip link and menu Escape tested. Automated tools find only part of WCAG; see §4.2 |
| **E2E covers workflows A–H** | Met | `frontend/e2e/workflows.spec.ts`, one test per workflow (mapping in DEVELOPMENT.md §3.5) |

## 4. Incomplete work, limitations and decisions taken

1. **Workflows A to H were not written down before this phase.** I mapped them from the roadmap milestones: A Writing DNA, B resources, C professional writing knowledge, D research, E generation, F review, G learning, H account and data. The roadmap gives Workflow H its final sign-off in Phase 9 (production readiness); the account and data parts are covered here.
2. **Accessibility beyond automation.** axe covers roughly a third to a half of WCAG success criteria. A manual pass with a screen reader (VoiceOver, NVDA) and at 200% and 400% zoom remains for the Phase 9 gate.
3. **Browsers.** The suite runs in Chromium only. The plan lists WebKit and Firefox as well; adding them is a configuration change but doubles CI time, so it is left for Phase 9.
4. **Library delete** uses each type's existing endpoint instead of a new `DELETE /library/{id}`, so ownership checks and side effects stay in one place. API.md is updated to say so.
5. **Deletion keeps the audit trail** (who signed in, exported, deleted) with the IP address and user agent erased; everything else in the workspace is removed. Rows in `ai_usage` and `background_jobs` belong to the workspace and are deleted with it, so cost history for a deleted account is not kept. If finance needs it, aggregate it before deletion (a Phase 9 decision).
6. **The export ZIP is built in memory** in the worker. Original files are capped at 500 MB in total (others are listed in the README). Streaming to storage would be needed for much larger workspaces.
7. **Learning only from the person's own writing (open question).** Nothing was changed, as asked: the database already refuses analysis of `ai_assisted` samples, and no control adds AI drafts to the samples. Allowing it later is one flag on a sample plus that constraint, so it stays easy to change.
8. **No live AI call was made**; no provider keys are configured here. The E2E suite uses the same deterministic doubles as the backend tests, so it proves the product's flow, not model quality.

## 5. Configuration added

| Variable | Default | Meaning |
|---|---|---|
| `EXPORT_RETENTION_DAYS` | `7` | Days an export stays downloadable |
| `EXPORT_MAX_ORIGINAL_BYTES` | `524288000` (500 MB) | Original files included per export |
| `EXPORT_MAX_PER_DAY` | `3` | Exports a person can request per day |

A daily Celery beat entry (`expire-data-exports`) deletes expired exports. The E2E suite needs the `writing_ai_e2e` database, which `infrastructure/docker/postgres/init.sql` now creates.

## 6. Files

**Backend, new:** `app/models/account_data.py`; `migrations/versions/20261218_0008_account_data_and_writing_defaults.py`; `app/domain/account_data/{__init__,usage,export,deletion}.py`; `app/api/v1/overview.py` (Library and dashboard); `tests/api/test_account_data_api.py`; `tests/security/test_audit_log_protection.py`; `tests/e2e/{__init__,server}.py` (test-only API server for the browser suite).

**Backend, changed:** `app/api/v1/account.py` (usage, exports, deletion, defaults), `app/api/v1/auth.py`, `app/schemas/auth.py`, `app/models/identity.py`, `app/models/__init__.py`, `app/core/config.py`, `app/main.py`, `app/workers/tasks.py`, `app/workers/celery_app.py`, `.env.example`.

**Frontend, new:** `src/app/(app)/library/page.tsx`; `src/lib/account.ts` and `account.test.ts`; `src/components/account/{usage-meters,settings-sections}.tsx`; `playwright.config.ts`; `e2e/{support.ts,workflows.spec.ts,responsive.spec.ts}`.

**Frontend, changed:** `src/app/(app)/dashboard/page.tsx` (rewritten), `src/app/(app)/settings/page.tsx`, `src/app/(app)/studio/page.tsx` (defaults and quick-start topic), `src/app/(app)/research/[id]/page.tsx` (citation button names), `src/app/(auth)/login/page.tsx` (deleted-account notice), `src/components/app-shell.tsx` (rewritten), `src/components/ui/button.tsx`, `src/app/globals.css`, `package.json`, `pnpm-lock.yaml`, `openapi.json`, `src/lib/api/schema.d.ts`.

**Infrastructure and docs:** `.github/workflows/ci.yml` (new `e2e` job), `infrastructure/docker/postgres/init.sql`, this report, `README.md`, `docs/ROADMAP.md`, `docs/DEVELOPMENT.md` (§3.5), `docs/API.md`.
