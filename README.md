# LinkedIn Writing Intelligence Platform

> An AI writing platform that learns how you think, researches what matters, and writes in your voice.

**Project status:** Phases 1 (Foundation), 2 (Resources), 3 (Writing DNA), 4 (Professional Writing Mastery), 5 (Research), 6 (Orchestrator and generation), 7 (Critic, refinement and learning), 8 (Web experience) and 9 (Production readiness) implemented. Phase 1: accounts and authentication, personal workspaces with database-enforced tenant isolation, durable background jobs, the AI model registry with cost metering, and the web app shell. Phase 2: the resource library (PDF, Word, text and Markdown uploads, SSRF-safe web page imports, notes), processing into searchable passages, hybrid keyword and semantic search, usage permissions enforced by a retrieval gateway, and the Resources UI. Phase 3: Writing DNA, a persistent, versioned, evidence-backed profile of how the user writes, learned only from their own samples and correctable observation by observation. Phase 4: Professional Writing Mastery, the admin-governed craft knowledge base (10 domains, 66 skills, 10 writing modes with rubrics, an original seed corpus) with review and approval, regression-tested publishing and a retrieval test console in the Skill Manager. Phase 5: the Research Studio, which searches the web, reads sources through the SSRF-safe fetcher, extracts claims, verifies every quote against the stored source text in code, labels claims supported, single-source, conflicting, outdated or unverified, and writes a brief in which every point cites real claims. Phase 6: the Writing Studio, where a resumable ten-step orchestrator understands the request, picks a writing mode, gathers professional knowledge, Writing DNA, the user's permitted resources and verified research as four separate sources within a token budget, plans angles, streams the draft, checks every citation marker in code, and saves versioned drafts with a provenance panel and per-step cost. Phase 7: every draft is reviewed by layered checks (an editor model scoring the mode's rubric, plus code checks for unsupported or miscited claims, stock phrases, repetition, formatting, length and drift from the user's Writing DNA), improved by targeted edits under a diff guard that keeps untouched text intact and keeps the best version, and the user's edits become learning proposals that change the Writing DNA only when approved. Phase 8: the complete web experience, with a dashboard that guides a new account through setup, a Library of every draft, project and research brief with search and filters, Settings for writing defaults, usage against plan limits, a full data export (ZIP) and account deletion, responsive layouts down to 360 px, and an accessibility pass (WCAG 2.2 AA checks with axe on every page) backed by browser tests of workflows A to H. Phase 9: production readiness, with metrics and tested alert rules, private error reporting, a nonce-based Content-Security-Policy, dependency, static-analysis, image and ZAP scans in CI, load tests meeting the latency targets at 100,000 indexed passages, encrypted backups with a verified restore drill, a Render deployment blueprint, runbooks and a launch checklist. See the [phase 1](docs/phase-reports/phase-1.md), [phase 2](docs/phase-reports/phase-2.md), [phase 3](docs/phase-reports/phase-3.md), [phase 4](docs/phase-reports/phase-4.md), [phase 5](docs/phase-reports/phase-5.md), [phase 6](docs/phase-reports/phase-6.md), [phase 7](docs/phase-reports/phase-7.md) [phase 8](docs/phase-reports/phase-8.md) and [phase 9](docs/phase-reports/phase-9.md) reports.

## Documentation

Start with [docs/BLUEPRINT.md](docs/BLUEPRINT.md), which maps every planning section to its document, then review [docs/DECISIONS.md](docs/DECISIONS.md).

| Document | Contents |
|---|---|
| [PRD.md](docs/PRD.md) | Product requirements, functional and non-functional requirements, feature breakdown, success metrics, MVP and future scope |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | System architecture, backend structure, AI provider abstraction, background processing, frontend architecture |
| [INTELLIGENCE.md](docs/INTELLIGENCE.md) | Five intelligence components, retrieval, Resource Intelligence, Writing DNA, professional knowledge, research verification, orchestration, writing modes, critic, learning |
| [DATABASE.md](docs/DATABASE.md) | Schema, ER diagrams, indexing and vector strategy, row-level security, data lifecycle |
| [API.md](docs/API.md) | REST API conventions and endpoint catalogue |
| [SECURITY.md](docs/SECURITY.md) | Threat model, authentication, authorization, SSRF and upload safety, LLM security, privacy |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | Toolchain, local workflow, testing strategy, deployment, infrastructure |
| [COSTS.md](docs/COSTS.md) | AI and infrastructure cost model with current prices |
| [RISKS.md](docs/RISKS.md) | Technical risk register |
| [ROADMAP.md](docs/ROADMAP.md) | Phases, dependencies, estimates, milestones |
| [PERFORMANCE.md](docs/PERFORMANCE.md) | Load-test method, results against NFR-1 and NFR-2, query-plan findings |
| [LAUNCH_CHECKLIST.md](docs/LAUNCH_CHECKLIST.md) | What is verified in the repository and what remains at deploy |
| [runbooks/](docs/runbooks/) | Deploy and rollback, incidents per alert, backup and restore |
| [DECISIONS.md](docs/DECISIONS.md) | Decisions that need approval |

## Stack

Next.js · React · TypeScript · Tailwind CSS · shadcn/ui · Tiptap — Python · FastAPI · Pydantic · SQLAlchemy · Alembic · Celery — PostgreSQL + pgvector · Redis · S3-compatible storage — Docker.

## Getting started

### Prerequisites

Docker (for PostgreSQL with pgvector, Redis and Mailpit), Python 3.13 with [uv](https://docs.astral.sh/uv/), Node.js 22 with pnpm 10.

### 1. Start the infrastructure

```bash
docker compose up -d          # PostgreSQL 16 + pgvector, Redis 7, Mailpit (mail UI at http://localhost:8025)
```

The database init script creates a dedicated application role, `writing_ai`, that is **not** a superuser. This matters: superusers bypass row-level security, so the app must never connect as one. `/api/v1/health/ready` reports it if it does.

### 2. Backend (FastAPI)

```bash
cd backend
cp .env.example .env          # local values only; never commit .env
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000                     # API, docs at http://localhost:8000/api/docs
uv run celery -A app.workers.tasks worker -Q ingest,fetch,ai,research,maintenance --loglevel=INFO
uv run celery -A app.workers.tasks beat --loglevel=INFO              # job sweeper and nightly clean-up
```

AI features are optional locally. Without `ANTHROPIC_API_KEY`, `/api/v1/health/ready` lists text generation under `degraded_features` and resources get no category or tag suggestions. Without `VOYAGE_API_KEY`, resources are processed and keyword-searchable but marked "Semantic indexing is not configured"; after adding the key, use **Process again** on each resource. Nothing pretends to work.

**Research Studio.** Research needs both a web search key and the AI key: set `TAVILY_API_KEY` (search, D-07) and `ANTHROPIC_API_KEY` in `backend/.env`. Without either, the Research page says which key is missing and refuses to start runs (HTTP 503); it never shows invented results. Each search call is metered at `SEARCH_COST_PER_CALL_USD` and runs are capped per workspace (`RESEARCH_MAX_RUNS_PER_MONTH`, `RESEARCH_MAX_ACTIVE_RUNS`).

**Writing Studio.** Drafting needs `ANTHROPIC_API_KEY`; without it the Studio says so and refuses to start (HTTP 503). Research before writing also needs `TAVILY_API_KEY`. Runs are capped per workspace (`GENERATION_MAX_RUNS_PER_MONTH`, `GENERATION_MAX_ACTIVE_RUNS`) and each shows its estimated and maximum cost before it starts. Drafts use only published professional knowledge, so publish the seed corpus (below) first for the best results. To compare the full pipeline with a plain single-prompt draft, run `uv run python -m app.scripts.blind_compare --email you@example.com --requests requests.json --out ./blind` (spends real credit; see the script's docstring).

**Review, refinement and learning.** Each new draft is reviewed and, by default, improved once (`max_refinement_cycles`, 0 to 3). On a draft, **Check again** re-reviews a version and **Improve with AI** fixes what failed in the current version; both run in the background, count toward the run quotas and need `ANTHROPIC_API_KEY`. Refinement edits are rejected if they change more than `REFINE_UNTOUCHED_CHANGE_MAX` (5%) of text outside the flagged sentences. When the same change is made to `LEARNING_MIN_OCCURRENCES` (3) recent AI drafts, it is proposed under **Writing DNA → Learning**; nothing changes until it is approved.

**Skill Manager (Professional Writing Mastery).** Platform roles are granted only from a trusted shell, never over HTTP. After registering and verifying your account:

```bash
uv run python -m app.scripts.grant_role --email you@example.com --role admin   # audited; --revoke to remove
uv run python -m app.scripts.seed_mastery                                       # idempotent; imports the original seed corpus
```

Seeded knowledge arrives **in review**. Review it in **Skill Manager → Review queue**, approve it, then **Publish**: a publication goes live only if the golden retrieval queries keep their recall (`MASTERY_MIN_RECALL`, `MASTERY_REGRESSION_TOLERANCE`). Until something is published, writing uses no professional knowledge.

Uploaded files, fetched snapshots and extracted text are stored under `backend/.data/objects` (`STORAGE_BACKEND=local`). Staging and production must use S3-compatible storage (`STORAGE_BACKEND=s3`); the app refuses to start otherwise.

### 3. Frontend (Next.js)

```bash
cd frontend
cp .env.example .env.local    # API_ORIGIN, where /api/* is proxied
pnpm install
pnpm dev                      # http://localhost:3000
```

The browser only talks to the web origin; Next.js proxies `/api/*` to FastAPI, so auth cookies are first-party.

### 4. Tests and checks

```bash
cd backend
uv run pytest                 # needs PostgreSQL and Redis; uses the writing_ai_test database and Redis db 15
uv run ruff check . && uv run mypy app

cd ../frontend
pnpm test && pnpm lint && pnpm typecheck && pnpm build
```

When the API changes, regenerate the typed client: `uv run python -m app.scripts.export_openapi ../frontend/openapi.json` in `backend`, then `pnpm api:types` in `frontend`. CI fails if either is stale.

### Full stack in containers

```bash
docker compose --profile full up --build   # migrate, api, worker, beat and web as well
```
