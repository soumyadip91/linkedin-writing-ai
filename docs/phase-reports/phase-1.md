# Phase 1 report: Foundation

**Date:** 15 December 2026 · **Branch:** `phase-1-foundation` · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 1, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md).

## 1. Summary

Phase 1 delivers the platform every later phase builds on. It contains no writing features yet.

| Area | What exists now |
|---|---|
| Accounts and auth | Registration with email verification, sign-in, refresh-token rotation with reuse detection, sign-out, forgot/reset password, change password, session list and remote sign-out, profile with an explicit AI-training opt-in (off by default) |
| Tenancy | A personal workspace per user. PostgreSQL row-level security (forced, policy per table) on every workspace-scoped table, plus API-level ownership checks |
| RBAC | Roles `user`, `admin`, `support` and six permissions seeded by migration; `require_role` dependency. No admin endpoints yet (they arrive with the features they administer) |
| Background jobs | PostgreSQL-backed job table as the source of truth, Celery delivery, idempotency keys, retries with exponential backoff, dead-lettering, timeouts, cooperative cancellation, heartbeats, a sweeper that re-delivers lost jobs, live progress over Server-Sent Events |
| AI layer | Task-based model registry (`config/ai_tasks.yaml`), Anthropic adapter with server-side refusal fallback, effort settings, typed errors for refusals and truncation, a versioned price table, per-request cost ceiling and usage metering that survives caller rollbacks |
| Platform | Typed settings with production safety checks, structured logging with secret redaction, RFC 9457 error responses, request IDs, security headers, CSRF protection, CORS allowlist, Redis rate limits, health and readiness checks |
| Frontend | Next.js 16 App Router shell: sign-in, registration, email verification, forgot/reset password, dashboard and settings (profile, password, sessions). Typed API client generated from the backend's OpenAPI schema, with CSRF handling and transparent session refresh |
| Delivery | Docker Compose (infrastructure, plus a `full` profile for the whole stack), backend and frontend Dockerfiles (non-root), GitHub Actions CI with secret scanning, setup instructions in the README |

## 2. Test and check results (run on 15 December 2026)

All results below come from actual runs in the build environment (PostgreSQL 16.15, Redis 7.0.15, Python 3.13.18, Node 22.23.5).

| Check | Result |
|---|---|
| Backend tests (`uv run pytest`) | **70 passed**, 1 deselected (the live Anthropic call, which needs an API key) |
| Backend lint (`ruff check`, `ruff format --check`) | Clean |
| Backend types (`mypy --strict app`) | Clean, 51 files |
| Migrations | Upgrade, downgrade to base and upgrade again succeed; `alembic check` reports no drift |
| Frontend tests (`vitest`) | **20 passed** |
| Frontend lint and types (`eslint`, `tsc --noEmit`) | Clean |
| Frontend production build (`next build`) | Succeeds; 9 routes |
| Real Celery worker | A job dispatched through Redis was picked up and completed by a real worker process |
| End-to-end smoke through the web proxy | csrf, register, login, me and refresh all succeed through Next.js on port 3000; a request with a foreign Origin is refused (403) |

What the backend tests cover:

- **Auth (17 tests):** the full lifecycle, identical responses for existing and new emails, the weak-password policy, email normalisation, single-use verification tokens, generic login errors, progressive lockout and unlock, refresh rotation, the 15-second grace window, family revocation on token reuse, reset flow (single use, all sessions revoked), change password (other devices signed out, current device kept even after a refresh), session revocation including another user's session (404), profile validation, unauthenticated access, forged tokens.
- **Tenant isolation (6 tests):**
  - The app role cannot bypass RLS.
  - Every table with `workspace_id` has forced RLS and a policy, apart from two documented exemptions.
  - Cross-workspace reads, updates, deletes and inserts are blocked.
  - With no workspace context, no rows are visible.
  - The audit log is append-only.
  - Over the API, another user's job returns 404 for get, list, cancel and the event stream.
- **HTTP protections (9 tests):** CSRF required and matched, origin checks, a CORS allowlist, security headers, request-ID validation, httpOnly cookies, problem+json without echoing submitted values, health and readiness, and login rate limiting.
- **Jobs (13 tests):**
  - Success, permanent failure, and hidden internal errors.
  - Retry, then dead-letter.
  - Timeouts, unknown job types, and cancel both before and during a run.
  - Idempotency keys.
  - Sweeper re-delivery and recovery of stale running jobs (a simulated worker crash).
  - Progress published to Redis, the SSE stream, cancel over the API, and the auth clean-up job.
- **AI layer (9 tests plus 16 unit tests):**
  - Successful and failed calls are metered, and failed calls are still recorded when the caller rolls back.
  - The cost ceiling blocks a request before it reaches the provider.
  - The adapter builds the right request: fallback beta, effort, caching, and no deprecated sampling or thinking parameters.
  - Fallback models are detected.
  - Refusals and truncated output are never returned as success.
  - SDK errors are mapped to typed errors.
  - The adapter tests use a stub of the SDK client. No live provider call was made.

## 3. Acceptance criteria (from ROADMAP.md)

| Criterion | Status |
|---|---|
| App starts with one command | **Not verified here.** `docker compose --profile full up --build` is written, but this build environment has no Docker daemon. Every component was started and verified individually with native PostgreSQL and Redis instead. Needs one run on a machine with Docker. |
| Auth flows end to end | **Met at API level** (automated tests through the real HTTP stack and database) and by a manual smoke test through the web proxy. **No browser-driven E2E test yet** (Playwright was not set up; planned for Phase 2 alongside the first interactive writing screens). |
| Tenant-isolation and RLS tests pass | **Met.** |
| CI green | Will be confirmed on the pull request. |
| Jobs survive a worker restart | **Met by design and simulation:** late acknowledgement and reject-on-worker-lost in Celery, heartbeats, and a sweeper test that recovers jobs whose worker died. A live kill-the-worker test was not run. |

## 4. Fixes made while testing

These defects were found by the new tests and fixed before commit:

1. Registration lazy-loaded a relationship inside async code (a `MissingGreenlet` error). The role link is now inserted directly.
2. Changing the password could sign out the current device if it had refreshed, and left rotated tokens on other devices usable for up to 10 minutes. It now revokes every other session family, including rotated rows, and keeps the caller's own family.
3. The SSE stream could miss a final event that was published between reading the snapshot and subscribing. It now subscribes first, then reads the snapshot.
4. An unknown model in cost calculation raised a generic error. It now raises a configuration error.
5. Time zones are now validated against the IANA database, and `tzdata` was added so slim containers validate the same way.

## 5. Configuration

| Setting | Required | Notes |
|---|---|---|
| `DATABASE_URL` | Yes | Must use a non-superuser role (see `infrastructure/docker/postgres/init.sql`) |
| `REDIS_URL` | Yes | Rate limits, job progress, Celery broker |
| `JWT_SECRET` | In staging and production | At least 32 random characters; the app refuses to start without it |
| `COOKIE_SECURE=true`, `EMAIL_BACKEND=smtp`, explicit `CORS_ORIGINS` | In staging and production | Enforced at start-up |
| `SMTP_*` | For email | Mailpit locally |
| `ANTHROPIC_API_KEY` | Optional in Phase 1 | Needed from Phase 3 (Writing DNA) |
| `API_ORIGIN` (frontend) | Yes | Where Next.js proxies `/api/*` |

## 6. Known limitations and incomplete work

- **Object storage (S3 or MinIO) is not wired up yet.** It is first needed for uploads in Phase 2, so it was left out of Compose rather than shipped unused.
- **Email templates are plain text.** Delivery failures are logged (without content) and the user can request the email again.
- **Rate limits use fixed windows.** This is adequate for abuse control; sliding windows can come later if needed.
- **Embeddings and pgvector are not exercised yet** (Phase 2 and later). The PostgreSQL in this build environment has pgvector 0.6.0, while CI and Compose use the `pgvector/pgvector:pg16` image, which ships a current release. The iterative index scans planned in DATABASE.md need 0.8 or later.
- **`/api/v1/health/ready` is public and reports the migration version and role safety.** Restrict it at the load balancer in production, or move the details behind admin authentication in Phase 9.
- **The frontend has no dark mode and no design-system documentation yet.** Tiptap arrives with the editor in Phase 6.
- **GitHub Action versions are pinned to major tags.** They could not be checked against the latest releases from this environment.

## 7. Next phase

Phase 2 (Resource ingestion): uploads to object storage, safe parsing, the SSRF-hardened fetcher, chunking and embeddings, and the first Playwright end-to-end tests. It is not started until you approve this phase.
