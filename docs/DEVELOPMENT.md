# Development, Testing, Deployment, and Infrastructure

**Status:** Phase 0 draft, awaiting approval
**Blueprint sections covered:** 16 (Testing strategy), 17 (Deployment strategy), 18 (Infrastructure requirements), plus the developer workflow that README.md will summarise.

---

## 1. Toolchain (pinned in Phase 1 with lockfiles)

| Area | Choice |
|---|---|
| Python | 3.12 (3.13 compatible), managed with `uv`; `pyproject.toml` + `uv.lock` |
| Backend libs | FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2.0 (async, `asyncpg`), Alembic, Celery 5, redis-py, httpx, structlog, OpenTelemetry, argon2-cffi, PyJWT, pypdf, pdfplumber, python-docx, defusedxml, trafilatura, charset-normalizer, pgvector (Python), official provider SDKs (`anthropic`, `voyageai`, search SDKs) |
| Quality | ruff (lint + format), mypy (strict for new modules), import-linter, bandit, pip-audit |
| Node | Node 22 LTS, pnpm, `pnpm-lock.yaml` |
| Frontend libs | Next.js (App Router), React, TypeScript strict, Tailwind CSS, shadcn/ui (Radix), TanStack Query, React Hook Form, Zod, Tiptap, openapi-typescript + openapi-fetch |
| Frontend quality | ESLint, Prettier, `tsc --noEmit`, Vitest, Testing Library, Playwright, axe-core |
| Containers | Docker, Docker Compose v2 |
| CI | GitHub Actions |
| Secrets scanning | gitleaks (pre-commit and CI) |

Exact versions are chosen at the start of Phase 1 against then-current stable releases and recorded in lockfiles and this document.

## 2. Local development workflow (target for README)

```bash
git clone <repo> && cd linkedin-writing-ai
cp .env.example .env                      # fill provider keys you have; others stay empty
docker compose up -d postgres redis minio # infrastructure only
cd backend && uv sync && uv run alembic upgrade head && uv run python -m app.scripts.seed
uv run uvicorn app.main:app --reload      # API on :8000
uv run celery -A app.workers.celery_app worker -Q ingest,ai,research,fetch,maintenance -l info
cd ../frontend && pnpm install && pnpm dev # web on :3000
# tests
cd backend && uv run pytest
cd frontend && pnpm test && pnpm e2e   # e2e: see §3.5
```

`docker compose up` with the `full` profile also runs API, worker, and frontend containers for a one-command start. MinIO provides S3-compatible storage locally.

**Missing credentials:** features whose provider key is absent are reported by `/health/ready` as `degraded: ["research: no search provider configured"]`, and the UI shows the feature as unavailable with the configuration hint. No fake responses are ever returned.

## 3. Testing strategy (Blueprint §16)

### 3.1 Test pyramid and tools

| Level | Scope | Tools | Runs |
|---|---|---|---|
| Unit | Pure logic: stylometry, segmentation, token budgeting, RRF fusion, SSRF IP classification, claim quote matching, refinement diff guard, permission predicate builder, Zod schemas, UI components | pytest, hypothesis (property tests for parsers and budgeting), Vitest + Testing Library | Every push |
| Integration | Repositories against real PostgreSQL + pgvector, Redis, MinIO; Celery tasks in eager and real-worker modes; parsers on fixture files | pytest + testcontainers (or Compose services in CI) | Every push |
| API | Every endpoint: success, validation errors, auth required, authorization, pagination, rate limits, idempotency | pytest + httpx AsyncClient | Every push |
| Security | Tenant-isolation matrix (generated over all endpoints), RLS coverage check, SSRF corpus (private IPs, rebinding, redirects, IPv6 tricks, encodings), upload abuse corpus (polyglots, zip bombs, oversized), CSRF, session rotation and reuse detection, prompt-injection fixtures | pytest; OWASP ZAP baseline scan against staging | Every push (ZAP nightly) |
| Provider contract | Adapters' request building and response parsing against recorded real responses (cassettes recorded once from real APIs, secrets scrubbed) | pytest + respx/vcrpy | Every push |
| Live provider smoke | Small real calls to each configured provider | pytest marker `live`, requires keys | Nightly on staging, and before release |
| AI quality evals | Writing quality, voice match, critic accuracy, retrieval quality, research faithfulness (see 3.3) | Custom eval harness in `backend/tests/evals` | On demand + before changing prompts/models; nightly subset |
| End-to-end | Workflows A–H through the browser against a full stack | Playwright (Chromium, WebKit, Firefox; mobile viewport) | On PR to main (smoke), nightly (full) |
| Accessibility | Automated axe checks on every page in E2E; manual keyboard and screen-reader pass per phase | axe-core, manual | E2E + phase gate |
| Performance | API latency, search latency at 100k segments, ingestion throughput, worker saturation | k6 or Locust, seeded synthetic data | Phase 9 and before major releases |

### 3.2 Test doubles policy

- Fake AI providers exist **only** in `tests/` and are registered only when `APP_ENV=test`. Production and staging startup fail if a fake provider is configured.
- Fakes return deterministic, schema-valid outputs labelled as fixtures, to test orchestration logic (step sequencing, budgeting, retries, persistence, failure handling), not writing quality.
- Writing quality is only ever assessed with real model calls in the eval harness.

### 3.3 AI evaluation harness

| Eval set | Contents | Metric | Gate |
|---|---|---|---|
| Retrieval golden set | ~150 queries over a fixture corpus with labelled relevant segments, plus permission traps | Recall@10, nDCG@10, zero permission violations | Recall@10 must not drop > 3 points vs baseline |
| PWM retrieval | ~100 (request, mode) → expected knowledge items | Hit rate of required items in top-k | Blocks PWM publish on regression |
| DNA fidelity | 5–10 consenting authors' corpora (or public-domain authors for development) split into train/held-out | Observation evidence validity (100%), stylometric distance of generated text to held-out text vs baseline LLM, blind author preference | Evidence validity 100%; preference tracked |
| Critic accuracy | ~200 drafts with seeded defects (fabricated stats, clichés, voice drift, weak hook, unsupported claims) and clean controls | Detection recall per defect type, false-positive rate | Recall on fabricated claims ≥ 95%; FP rate tracked |
| Research faithfulness | ~50 topics; every claim checked for quote presence and correct attribution | Quote verification rate, unsupported-claim leakage into drafts | Zero unsupported numeric claims in final drafts |
| End-to-end quality | ~60 briefs across 10 modes | Blind human ratings (publishability, voice, specificity), edit distance after author edit | Tracked per release; regressions require sign-off |

LLM-as-judge is used only as a screening signal, calibrated against human ratings, never as the sole release gate.

### 3.4 CI pipeline

```mermaid
flowchart LR
  A[push / PR] --> L[Lint + format<br/>ruff, eslint, prettier]
  L --> T[Type check<br/>mypy, tsc]
  T --> U[Unit tests]
  U --> I[Integration + API +<br/>security tests<br/>Postgres, Redis, MinIO services]
  I --> M[Migration check<br/>upgrade head, downgrade -1, upgrade]
  M --> S[Supply chain<br/>pip-audit, pnpm audit,<br/>gitleaks, semgrep, bandit]
  S --> B[Build images<br/>trivy scan]
  B --> E[E2E smoke<br/>Playwright on Compose stack]
  E --> D{main?}
  D -->|yes| ST[Deploy staging<br/>migrate, smoke, live provider checks]
  ST --> PR[Manual approval → production]
```

Coverage targets: ≥ 80% lines on `domain/`, `intelligence/`, `ingestion/`, `fetcher/`; 100% of endpoints in the tenant-isolation matrix.

### 3.5 Running the browser end-to-end tests (Phase 8)

`frontend/e2e/` holds the Playwright suite: workflows A to H (`workflows.spec.ts`) and the responsive and accessibility pass (`responsive.spec.ts`). Every app page is checked with axe-core against the WCAG 2.0, 2.1 and 2.2 A and AA rules at 360 px and 1280 px wide, and must not scroll sideways on a phone.

| Workflow | What the test does in the browser |
|---|---|
| A | Paste three samples, build the Writing DNA, analyse again |
| B | Write a note resource, wait for processing, find it in the library |
| C | As an admin, open the Skill Manager and a writing mode |
| D | Run research and open the brief's summary and claims |
| E | Write a draft in the Studio and open it |
| F | Review the draft and check it again |
| G | Rate a version; the same edit on three AI drafts creates a learning proposal (not before); approve it |
| H | Writing defaults pre-fill the Studio, the Library filters, usage meters, a data export downloads as a ZIP, the account is deleted and can no longer sign in |

`pnpm e2e` (from `frontend/`) starts both servers itself: the real API with deterministic provider doubles and an in-process job loop (`backend/tests/e2e/server.py`, port 8100, database `writing_ai_e2e`, Redis db 14), and a production build of the web app on port 3100 that proxies `/api` to it. It needs PostgreSQL and Redis running and the `writing_ai_e2e` database (created by `infrastructure/docker/postgres/init.sql`). No external service is called and no API key is needed. Set `E2E_SKIP_BUILD=1` to reuse a build made with `API_ORIGIN=http://127.0.0.1:8100`. The API server refuses to start unless `APP_ENV=test` and the database name ends in `_e2e`. CI runs the suite in the `e2e` job.

## 4. Deployment strategy (Blueprint §17)

### 4.1 Environments

| Env | Purpose | Data | Deploy trigger |
|---|---|---|---|
| local | Development | Seed + fixtures | Manual |
| ci | Automated tests | Ephemeral | Every push |
| staging | Pre-production, live provider checks, demo | Synthetic + owner test accounts; never real user content | Merge to `main` |
| production | Users | Real | Manual promotion of a staging-verified image |

Preview environments per PR are optional (cost) and use synthetic data only.

### 4.2 Release process

1. Build immutable images tagged with git SHA (one backend image used for API, workers, fetcher; one frontend image).
2. Staging deploy: run `alembic upgrade head` as a one-off release job, then roll services.
3. Smoke tests and live-provider checks on staging.
4. Promote the same image to production; release job runs migrations (expand-only), then rolling restart of API and workers with graceful shutdown (Celery warm shutdown, `acks_late` ensures in-flight tasks are redelivered).
5. Post-deploy checks: readiness, error rate, job success rate; automatic rollback of application images on failed health checks. Database rollback is by forward fix (expand/contract migrations make app rollback safe).

### 4.3 Hosting recommendation (decision D-08)

**MVP: managed PaaS** (Render is the reference design; Railway or Fly.io are equivalent alternatives).

| Component | MVP hosting | Scale-up path (V2 / enterprise) |
|---|---|---|
| Frontend (Next.js) | PaaS web service (or Vercel) | Same, or containers behind CDN |
| API | PaaS web service, 2 instances | AWS ECS Fargate / Kubernetes with autoscaling |
| Workers + fetcher | PaaS background workers (separate services per queue group) | Autoscaled by queue depth |
| PostgreSQL + pgvector | Managed PostgreSQL with pgvector, PITR enabled | AWS RDS/Aurora PostgreSQL with read replica |
| Redis | Managed Redis-compatible store | ElastiCache |
| Object storage | S3 or Cloudflare R2 (S3 API, no egress fees) | S3 with cross-region replication |
| Email | Postmark or Resend | Same |
| Errors / metrics / logs | Sentry + Grafana Cloud (OpenTelemetry) | Same or Datadog |
| DNS / TLS / WAF | Cloudflare | Same |

Rationale: the team should spend Phase 1–8 effort on the product, not on cluster operations. Everything is containerized and configured by environment variables, so moving to AWS later is a deployment change, not a rewrite.

Domains: `app.<domain>` (frontend) and `api.<domain>` (API) under one registrable domain so cookies work with `SameSite=Lax` and CORS stays strict.

### 4.4 Backup and recovery

| Item | Policy |
|---|---|
| PostgreSQL | Provider PITR (≥ 7 days) + nightly `pg_dump` (custom format) to a separate storage account, encrypted, 35-day retention, object lock |
| Object storage | Versioning on, lifecycle: non-current versions expire after 35 days |
| Redis | Not backed up (no source-of-truth data) |
| Secrets | Stored in platform secret manager; documented recovery owner |
| Targets | RPO ≤ 15 min, RTO ≤ 4 h |
| Drills | Quarterly restore of latest dump to an isolated database, verification queries, timing recorded in `docs/runbooks/restore.md` |

Implementation (Phase 9): `infrastructure/backup/` (`backup.sh`, `restore.sh`, `restore_drill.sh`, `verify.sql`, job image), scheduled by `render.yaml`; procedures in [runbooks/restore.md](runbooks/restore.md). Deployment and release steps: [runbooks/deploy.md](runbooks/deploy.md). Load tests: [PERFORMANCE.md](PERFORMANCE.md).

## 5. Infrastructure requirements (Blueprint §18)

### 5.1 Sizing for MVP (up to ~500 registered, ~150 monthly active users)

| Service | Size | Notes |
|---|---|---|
| Frontend | 1 instance, 0.5–1 vCPU, 1 GB | Mostly client-rendered workspace; SSR for shell |
| API | 2 instances, 1 vCPU, 2 GB | Async I/O; 2 instances for zero-downtime deploys |
| Workers (`ai`, `research`) | 1–2 instances, 1 vCPU, 2 GB, concurrency 8–16 (I/O-bound) | AI calls are network-bound; concurrency capped to respect provider rate limits |
| Workers (`ingest`, `maintenance`) | 1 instance, 2 vCPU, 4 GB, concurrency 2–4 | PDF parsing is CPU and memory heavy |
| Fetcher | 1 instance, 0.5–1 vCPU, 1 GB | Isolated egress |
| PostgreSQL | 2 vCPU, 4–8 GB RAM, 50–100 GB SSD | HNSW indexes should fit in RAM; 1M segments × 1024-d ≈ 4 GB vectors + index |
| Redis | 256 MB–1 GB | Broker + cache + rate limits |
| Object storage | 50–200 GB | Originals, snapshots, exports |

### 5.2 Scaling triggers

| Signal | Action |
|---|---|
| `ai` queue wait p95 > 30 s | Add AI worker instance |
| API p95 > 300 ms sustained with CPU > 70% | Add API instance |
| DB CPU > 70% or buffer cache hit < 99% | Scale DB instance; then read replica for search |
| Vector index > 60% of DB RAM | Evaluate `halfvec`/quantization, or move to larger instance |
| Provider 429 rate > 1% | Raise provider tier, add concurrency limiter, enable fallback model |

### 5.3 Observability

- Dashboards: request rate/latency/errors per route; job throughput, wait time, failure and dead-letter rates per queue; AI calls per task with latency, tokens, cost, error rate per provider/model; search and research cost; DB health.
- Alerts (paged to owner): API 5xx > 2% for 5 min, readiness failing, dead-letter spike, AI cost per hour > threshold, any SSRF-blocked burst, backup job failure.
- SLO reports monthly against NFR-1 to NFR-7.

## 6. Repository conventions

- Trunk-based with short-lived feature branches and PRs; conventional commits.
- `docs/` updated in the same PR as behaviour changes; ADRs in `docs/adr/NNNN-title.md` for every architectural decision after approval.
- Each phase ends with a phase report (`docs/phase-reports/phase-N.md`): implementation summary, files, tests run with real results, incomplete work, configuration, limitations, acceptance criteria status.
