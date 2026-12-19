# Phase 9 report: Production readiness

**Date:** 18 December 2026 · **Branch:** `phase-9-production-readiness` (from `main` after PRs #1 to #8 were merged) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 9: security hardening and ZAP, performance tests against the NFRs, monitoring and alerts, backups and a restore drill, staging and production deployment, runbooks, docs.

## 1. Summary

The product is ready to deploy, and everything that can be proven without hosting accounts has been proven here.
The deployment itself (Render staging and production) needs the owner's accounts and keys; it is described step
by step in the [deploy runbook](../runbooks/deploy.md) and tracked in the [launch checklist](../LAUNCH_CHECKLIST.md).

| Area | What exists now |
|---|---|
| Monitoring | `/metrics` (Prometheus format, bearer `METRICS_TOKEN`, 404 when unset, never reachable through the web app): request count and latency by route template, job queue depth, oldest wait, dead letters and failures, AI calls, cost and latency by provider, scrape health, build info. Nine alert rules with promtool unit tests, each linked to a runbook section. |
| Error reporting | Sentry (optional, `SENTRY_DSN`) for API and workers, scrubbed before sending: no request bodies, cookies, query strings, user details, local variables or log text. |
| Security hardening | Nonce-based Content-Security-Policy with `strict-dynamic` on every page (Next.js proxy), HSTS over HTTPS, COOP; one high-severity static-analysis finding fixed; refusal to run under `python -O`; CI now runs bandit, pip-audit, pnpm audit, trivy on all images, a ZAP baseline scan of the running app, and Dependabot. ASVS L2 verification written up in [SECURITY.md §13](../SECURITY.md). |
| Launch blocker fixed | Behind the web app's `/api` proxy, the API saw every user as the web server, so the per-IP limits on sign-in (10/min), registration (5/h) and password reset were shared by everyone: one person could lock all users out. Client addresses now come from a measured `TRUSTED_PROXY_HOPS`, counted from the right so a forged header cannot pick a bucket, with a token-protected endpoint to measure it on staging. |
| Performance | Load-test harness (seeder, 100k-passage generator, perf server, Locust profiles). Search missed NFR-2 at first (p95 ~1.5 s); three query-plan problems found and fixed ([PERFORMANCE.md §3](../PERFORMANCE.md)). Both NFR-1 and NFR-2 now met with margin. |
| Backups | `infrastructure/backup/`: encrypted (age) `pg_dump` with checksum and heartbeat, restore into a new database with verification (migration version, RLS enabled and forced on every tenant table, valid indexes, extensions, per-table row counts), a drill script, and a job image. Works as the non-superuser table owner, which is what managed providers give. |
| Deployment | `render.yaml` (D-08): public web service, private API with 2 instances and pre-deploy migrations, two worker pools, a single scheduler, nightly backup cron, private Redis (`noeviction`) and PostgreSQL 16. Render's `postgresql://` URLs are accepted; `RELEASE` defaults to the deployed commit. |
| Runbooks and docs | [deploy](../runbooks/deploy.md), [incident](../runbooks/incident.md) (one section per alert), [restore](../runbooks/restore.md) (with the drill log), [PERFORMANCE.md](../PERFORMANCE.md), [LAUNCH_CHECKLIST.md](../LAUNCH_CHECKLIST.md), updated SECURITY, DEVELOPMENT, ROADMAP and README. |

## 2. Test and check results (run on 18 December 2026, after the last code change)

| Check | Result |
|---|---|
| Backend tests (`pytest`, full suite) | **437 passed**, 2 deselected (live-provider tests that need API keys) |
| Backend coverage (NFR-14 ≥ 80%) | **81.3%** (13,525 statements). Now enforced in CI with `--cov-fail-under=80` |
| New Phase 9 backend tests | 15: metrics (404 without token, 401 with a wrong one, not under `/api`, route templates not raw ids, job gauges, no content or ids in output), forwarded-for check (404 / 401 / reports the right client), production requires a strong metrics token, error-report scrubbing, Sentry off without DSN and private with one; client IP from the right of `X-Forwarded-For`, forged entries ignored, short chains and garbage; provider database URLs; any-term search fallback only without semantic recall |
| Frontend tests (`vitest`) | **67 passed** (3 new: CSP builder) |
| End-to-end (Playwright, Chromium, `CI=1`) | **14 passed** (1.2 min), including workflow H and a new test: no CSP violations anywhere in workflows A–H |
| `ruff`, `ruff format --check`, `mypy app` | Clean (133 files) |
| Alembic | `upgrade head` clean; `alembic check` reports no drift. No new migration in this phase |
| OpenAPI | Regenerated; unchanged (120 paths) |
| Frontend `lint`, `typecheck`, `build` | Clean; build succeeds |
| bandit (medium and high) | 0 findings |
| pip-audit (locked production dependencies), pnpm audit (production) | No known vulnerabilities |
| shellcheck (backup scripts) | Clean |
| promtool `check rules` / `test rules` | 9 rules, SUCCESS / SUCCESS |
| NFR-1 load test | 50.2 req/s for 4 min, 11,845 requests, **p95 110 ms, p99 300 ms**, 0 failures |
| NFR-2 load test | 100k passages, 4 concurrent users, 2 min: hybrid **p95 300 ms**, p99 370 ms, 0 failures (before: p95 ~1,500 ms) |
| Restore drill | 1.62 GB database (68 tables, 208,574 rows) → 521 MB encrypted backup in 85–87 s → restored and verified in **84–94 s** in 3 consecutive runs, row counts and RLS identical every time; tampered file, wrong key and non-empty target refused |

**Not run here** (the sandbox's network blocks container registries and Debian mirrors): the image builds, trivy
and the image-based backup round trip. They run in the new CI `operations` job; the ZAP baseline runs in the
`e2e` job. Their results are on the pull request's checks. The first CI run found two problems, both fixed: the backup image reused Debian's existing `backup` user name, and ZAP raised 5 warnings (0 failures, 63 rules passed): a missing Cross-Origin-Embedder-Policy header and a redirect at `/` that streamed a 5 KB HTML body were fixed; the other three are documented in `infrastructure/security/zap-baseline.conf`. The second run found: one ZAP warning (the Next.js server writes a redirect's target as an untyped 10-byte body; scoped out for `/` only), and trivy findings in the API image, 11 Debian packages and 5 in pip's vendored libraries (not the app's own, whose locked versions are clean), fixed by applying OS security updates at build time and removing pip, npm and corepack from the runtime images. Trivy's secret patterns matched docstring examples in the Anthropic SDK; image scanning is now vulnerabilities only, with repository secrets covered by gitleaks.

## 3. Acceptance criteria (ROADMAP Phase 9 exit)

| Criterion | Status | Evidence |
|---|---|---|
| Workflow H | Met | E2E "H: defaults, library, usage, export and account deletion" passes |
| NFR targets measured | Met for NFR-1, NFR-2, NFR-7 (drill), NFR-13, NFR-14; NFR-11 partly | §2; [PERFORMANCE.md](../PERFORMANCE.md). Browsers: Chromium only in CI; Firefox and Safari are a manual pass on staging |
| Restore drill done | Met locally; repeat on staging | [restore.md §5](../runbooks/restore.md) |
| Launch checklist signed off | **Ready for sign-off**; the "at deploy" rows need the owner | [LAUNCH_CHECKLIST.md](../LAUNCH_CHECKLIST.md) |
| Security hardening + ZAP | Met; ZAP result on the PR | [SECURITY.md §13](../SECURITY.md) |
| Monitoring + alerts | Met; alert routing at deploy | `infrastructure/monitoring/` |
| Staging/prod deploy | **Not done: needs hosting accounts and keys** | [deploy.md §2](../runbooks/deploy.md) |
| Runbooks, docs | Met | §1 |

## 4. Incomplete work, limitations and decisions taken

1. **No live deployment.** Creating Render services, buckets, DNS and provider keys needs the owner's accounts.
   Nothing in this phase pretends otherwise; the blueprint has not been applied, and fields of it that the Render
   schema could not be fetched to validate (the schema host is blocked here) were checked one by one against
   Render's published reference.
2. **`TRUSTED_PROXY_HOPS` must be measured on staging** before users are invited. Locally, Next.js 16 passes
   `X-Forwarded-For` through without adding an entry; how Render's edge builds the header is not documented.
3. **The full-text GIN index cannot be used under row-level security** (the `@@` operator is not leakproof).
   Keyword search is a parallel scan of the workspace's passages, about 125 ms per 100k on this machine. That is
   inside the target with room; a workspace far beyond 100k passages would need a different design (for example,
   a per-workspace search table without RLS but with an enforced workspace predicate). Recorded, not built.
4. **Hybrid search no longer runs the any-term fallback when semantic search returned results.** Semantic search
   supplies recall; the fallback still runs in keyword mode and whenever semantic search is unavailable.
5. **Measurements are from one shared 4 vCPU machine**, with the provider's query-embedding time excluded and
   random vectors. Repeat on staging.
6. **ASVS open items:** no MFA, built-in password deny list instead of a breached-password service, no external
   penetration test, no semgrep, `style-src 'unsafe-inline'` for three inline widths, ZAP active scan not run
   ([SECURITY.md §13.3](../SECURITY.md)).
7. **Carried from Phase 8:** a manual screen-reader and zoom pass, Firefox/WebKit browser runs, and whether to keep
   aggregated cost history for deleted accounts. These need a person with the devices or a product decision.
8. **Learning from AI drafts** remains off by default, unchanged, as asked.

## 5. Configuration added

| Variable | Default | Meaning |
|---|---|---|
| `METRICS_TOKEN` | unset (endpoints return 404) | Bearer token for `/metrics` and `/api/v1/ops/forwarded-for`; ≥ 32 characters in production |
| `SENTRY_DSN`, `SENTRY_TRACES_SAMPLE_RATE` | unset, `0` | Error reporting, scrubbed |
| `RELEASE` | `RENDER_GIT_COMMIT` if set | Build label in error reports and metrics |
| `TRUSTED_PROXY_HOPS` | `0` | Proxies that append to `X-Forwarded-For` in front of the API |
| Backup job: `PG*`, `BACKUP_AGE_RECIPIENT`, `BACKUP_DEST`, `BACKUP_S3_ENDPOINT_URL`, `BACKUP_LABEL`, `BACKUP_HEARTBEAT_URL`, `AWS_*` | — | See `infrastructure/backup/backup.sh` |
| Restore: `BACKUP_AGE_IDENTITY`, `RESTORE_JOBS`, `DRILL_DATABASE`, `DRILL_DROP` | — | See `restore.sh`, `restore_drill.sh` |

The API image now starts uvicorn with `--no-proxy-headers`: client addresses come only from `TRUSTED_PROXY_HOPS`.

## 6. Files

**Backend, new:** `app/core/metrics.py`, `app/core/error_reporting.py`; `tests/api/test_observability.py`, `tests/unit/test_deployment_config.py`; `tests/perf/{__init__,seed,bulk_segments,server,locustfile}.py`.
**Backend, changed:** `app/core/config.py` (observability settings, `TRUSTED_PROXY_HOPS`, provider URL normalisation, `RELEASE` alias, `require_assertions`), `app/core/rate_limit.py` (client address), `app/core/request_context.py` (request metrics), `app/main.py`, `app/workers/celery_app.py`, `app/domain/resources/search.py` (id-array filtering, custom plans, fallback rule), `app/domain/resources/clean.py` (B613), `tests/integration/test_resource_pipeline.py`, `Dockerfile`, `pyproject.toml`, `uv.lock` (prometheus-client, sentry-sdk 2.x, pytest-cov), `.env.example`.
**Frontend:** new `src/proxy.ts`, `src/lib/csp.ts`, `src/lib/csp.test.ts`; changed `src/app/layout.tsx`, `next.config.ts` (COOP, bare host:port API origin), `e2e/support.ts`, `e2e/responsive.spec.ts`, `e2e/workflows.spec.ts`.
**Infrastructure:** new `render.yaml`; `infrastructure/backup/{backup.sh,restore.sh,restore_drill.sh,verify.sql,Dockerfile}`; `infrastructure/monitoring/{alerts.yml,alerts.test.yml,prometheus.yml}`; `infrastructure/security/zap-baseline.conf`; `.github/dependabot.yml`; `.github/workflows/ci.yml` (scans, coverage gate, ZAP, `operations` job).
**Docs:** new `docs/PERFORMANCE.md`, `docs/LAUNCH_CHECKLIST.md`, `docs/runbooks/{deploy,incident,restore}.md`, this report; changed `docs/SECURITY.md`, `docs/DEVELOPMENT.md`, `docs/ROADMAP.md`, `README.md`.
