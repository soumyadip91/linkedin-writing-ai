# System Architecture

**Status:** Phase 0 draft, awaiting approval
**Blueprint sections covered:** 3 (System architecture), 13 (Frontend architecture), 15 (Background processing architecture), plus the AI provider abstraction.
**Related:** [INTELLIGENCE.md](INTELLIGENCE.md) (sections 4–10), [DATABASE.md](DATABASE.md), [API.md](API.md), [SECURITY.md](SECURITY.md).

---

## 1. Architectural drivers

| Driver | Consequence for the design |
|---|---|
| Five intelligence components must stay logically separated | Separate Python packages, separate tables and embedding tables per corpus, one retrieval gateway that enforces corpus and permission rules |
| User data isolation is non-negotiable | Workspace-scoped ownership on every row, app-layer authorization plus PostgreSQL row-level security as defense in depth |
| Long-running AI and ingestion work | Asynchronous job model with durable state in PostgreSQL and execution on Celery workers |
| Untrusted content flows into LLM prompts | Orchestrator is code-driven (a deterministic workflow, not an autonomous agent); the LLM never decides what data it may access |
| Provider volatility (models and prices change quarterly) | Provider abstraction, model selection by configuration, cost table in config, per-step metering |
| Small team, commercial ambition | A modular monolith (one backend codebase, two process types) rather than microservices; boundaries are enforced in code so services can be split later |

## 2. Architecture style: modular monolith with asynchronous workers

One FastAPI codebase is deployed as two process types from the same image:

- **API process** (`uvicorn`, async): authentication, CRUD, search, job submission, Server-Sent Events.
- **Worker process** (`celery`): ingestion, embedding, Writing DNA analysis, research, generation, evaluation, refinement.

Rationale: the intelligence components share data access, configuration, and the provider layer. Microservices would add network failure modes, distributed transactions, and deployment overhead with no benefit at this scale. Package boundaries (import rules checked in CI with `import-linter`) keep the option to extract a service later, most likely the fetcher (for network isolation) and the worker pool for generation (for scaling).

## 3. System context and containers

```mermaid
flowchart LR
  subgraph Client
    B[Browser<br/>Next.js app]
  end

  subgraph Platform["Platform (our deployment)"]
    FE[Next.js server<br/>SSR + static assets]
    API[FastAPI API<br/>/api/v1]
    W1[Celery workers<br/>queues: ingest, ai, research]
    F[Fetcher workers<br/>queue: fetch<br/>egress-restricted]
    PG[(PostgreSQL 16+<br/>+ pgvector)]
    R[(Redis<br/>broker, cache, rate limits)]
    S3[(S3-compatible<br/>object storage)]
  end

  subgraph External
    LLM[LLM providers<br/>generation / evaluation]
    EMB[Embedding + rerank<br/>provider]
    SRCH[Search provider]
    WEB[Public web pages]
    MAIL[Transactional email]
    OBS[Error tracking<br/>+ metrics]
  end

  B -->|HTTPS| FE
  B -->|HTTPS, cookies| API
  FE -->|server-side fetch| API
  API --> PG
  API --> R
  API --> S3
  API -->|enqueue| R
  R --> W1
  R --> F
  W1 --> PG
  W1 --> S3
  W1 --> LLM
  W1 --> EMB
  W1 --> SRCH
  F --> WEB
  F --> S3
  API --> MAIL
  API --> OBS
  W1 --> OBS
```

### 3.1 Component responsibilities

| Container | Responsibilities | Does not |
|---|---|---|
| Next.js | Rendering, routing, forms, editor, client-side state, calling the API | Hold secrets or API keys, make authorization decisions, call AI providers |
| FastAPI API | AuthN/AuthZ, validation, CRUD, search, quotas, job creation, SSE progress, audit log | Run anything that may exceed ~2 s (enqueues instead) |
| Celery workers (`ingest`, `ai`, `research`) | Pipelines, AI calls, embeddings, analysis | Fetch arbitrary URLs directly (delegates to fetcher) |
| Fetcher workers (`fetch`) | The only component that makes outbound requests to user- or search-supplied URLs; SSRF controls; robots.txt; size/time limits | Access the database directly beyond writing fetch results (least privilege DB role) |
| PostgreSQL + pgvector | System of record, vector search, full-text search, job state, audit | — |
| Redis | Celery broker and result backend (short TTL), rate-limit counters, cache, SSE fan-out via pub/sub | Hold anything that must survive a restart (job truth lives in PostgreSQL) |
| Object storage | Original uploads, fetched HTML snapshots, exports | Serve files publicly (private bucket; short-lived presigned URLs only) |

## 4. Backend structure

The master prompt's structure is adopted with three justified changes: a `domain/` layer per bounded context instead of global `services/`, an explicit `retrieval/` gateway shared by all intelligence components, and a separate `fetcher/` package.

```
backend/
├── app/
│   ├── main.py                    # app factory, middleware, router mounting
│   ├── core/                      # config (pydantic-settings), logging, security primitives,
│   │                              # request context, errors, rate limiting, db session, RLS context
│   ├── api/v1/                    # routers only: parse → call service → serialize
│   │   ├── auth.py  users.py  resources.py  dna.py  mastery.py
│   │   ├── research.py  content.py  feedback.py  library.py  jobs.py  admin.py
│   ├── schemas/                   # Pydantic request/response models (API contract)
│   ├── models/                    # SQLAlchemy 2.0 ORM models
│   ├── repositories/              # data access; every query takes a WorkspaceScope
│   ├── domain/                    # business services per bounded context
│   │   ├── accounts/  resources/  library/  usage/  audit/
│   ├── intelligence/
│   │   ├── orchestrator/          # workflow definition, context assembly, token budgeting
│   │   ├── professional_mastery/  # PWM: knowledge model, retrieval adapters, rubrics, modes
│   │   ├── personal_dna/          # PWD: stylometry, LLM analysis, profile builder, versioning
│   │   ├── resource_intelligence/ # RIN: ranking, permission filters, passage selection
│   │   ├── research/              # RI: discovery, extraction, verification, brief
│   │   ├── generation/            # ideas, structure, drafting, attribution
│   │   ├── evaluation/            # critic, detectors, claim check, refinement planner
│   │   └── retrieval/             # hybrid search gateway (vector + FTS + RRF + rerank)
│   ├── ingestion/                 # parsers (pdf, docx, txt, md, html), cleaning, segmentation
│   ├── fetcher/                   # SSRF-safe HTTP client, robots, extraction
│   ├── ai/
│   │   ├── providers/             # anthropic.py, openai.py, ... (adapters)
│   │   ├── embeddings/            # voyage.py, openai.py
│   │   ├── search/                # tavily.py, brave.py, exa.py, anthropic_web.py
│   │   ├── prompts/               # versioned prompt templates (files, not inline strings)
│   │   ├── registry.py            # task → (provider, model, params) from config
│   │   └── metering.py            # token/cost accounting
│   └── workers/                   # Celery app, task wrappers, job state machine
├── migrations/                    # Alembic
├── tests/  (unit/ integration/ api/ security/ evals/)
└── pyproject.toml + uv.lock
```

**Layering rule (enforced by import-linter):** `api → domain/intelligence → repositories → models`. `intelligence/*` packages may not import each other except through `orchestrator` and `retrieval`. Nothing outside `ai/` imports a vendor SDK.

## 5. AI provider abstraction

### 5.1 Interfaces

Separate interfaces per capability (not one class with every method), because generation, embeddings, search, and rerank come from different vendors and have different failure modes.

```python
class TextGenerationProvider(Protocol):
    async def generate(self, req: GenerationRequest) -> GenerationResult: ...
    async def generate_structured(self, req: GenerationRequest, schema: type[T]) -> StructuredResult[T]: ...
    def stream(self, req: GenerationRequest) -> AsyncIterator[GenerationEvent]: ...

class EmbeddingProvider(Protocol):
    model_id: str
    dimensions: int
    async def embed(self, texts: list[str], input_type: Literal["document", "query"]) -> EmbeddingResult: ...

class RerankProvider(Protocol):
    async def rerank(self, query: str, documents: list[str], top_k: int) -> list[RerankHit]: ...

class SearchProvider(Protocol):
    async def search(self, query: SearchQuery) -> list[SearchHit]: ...
```

`GenerationResult` always carries `usage` (input, output, cache read, cache write tokens), `model`, `latency_ms`, `stop_reason`, and `provider_request_id`. A refusal or truncation (`max_tokens`) is a typed error, never a silent partial success.

### 5.2 Task-based model registry

Code asks for a **task**, never a model name:

```yaml
# config/ai_tasks.yaml (overridable via env)
tasks:
  classify_intent:     { provider: anthropic, model: ${AI_MODEL_FAST},    effort: low,    max_tokens: 1024 }
  extract_claims:      { provider: anthropic, model: ${AI_MODEL_FAST},    effort: low,    max_tokens: 4096 }
  dna_sample_analysis: { provider: anthropic, model: ${AI_MODEL_FAST},    effort: medium, max_tokens: 4096 }
  dna_synthesis:       { provider: anthropic, model: ${AI_MODEL_WRITER},  effort: high,   max_tokens: 16000 }
  idea_development:    { provider: anthropic, model: ${AI_MODEL_WRITER},  effort: high,   max_tokens: 8000 }
  draft:               { provider: anthropic, model: ${AI_MODEL_WRITER},  effort: medium, max_tokens: 16000, stream: true }
  critique:            { provider: anthropic, model: ${AI_MODEL_CRITIC},  effort: medium, max_tokens: 8000 }
  refine:              { provider: anthropic, model: ${AI_MODEL_WRITER},  effort: medium, max_tokens: 8000 }
  research_synthesis:  { provider: anthropic, model: ${AI_MODEL_CRITIC},  effort: medium, max_tokens: 8000 }
```

Proposed defaults (decision D-02): `AI_MODEL_WRITER=claude-opus-5-5`, `AI_MODEL_CRITIC=claude-sonnet-5-5`, `AI_MODEL_FAST=claude-haiku-5-5`. The critic uses a different model from the writer on purpose (independence, and it reduces self-preference bias).

### 5.3 Cross-cutting behaviour

| Concern | Implementation |
|---|---|
| Timeouts | Per task (e.g. 20 s classify, 180 s draft); streaming for anything with large `max_tokens` |
| Retries | SDK-level retries for 429/5xx/connection errors with exponential backoff and jitter; no retry on 4xx validation errors; idempotency at the job-step level |
| Fallback | Optional per task: secondary provider/model; fallback use is recorded on the step and visible in admin metrics |
| Structured output | Provider-native structured outputs where available; Pydantic validation always; one repair attempt, then a typed failure |
| Prompt caching | Stable prefix first (system prompt, mode definition, rubric, DNA profile), volatile content last; cache hit rate monitored |
| Metering | Every call writes an `ai_usage` record: workspace, user, job, step, task, provider, model, tokens by type, cost (from a versioned price table), latency, outcome |
| Budget guard | Pre-call estimate against per-request ceiling and remaining user quota; refuse before spending |
| No fabrication | No "mock" provider is registered outside the test settings; production startup fails if a test provider is configured or a required key is missing for an enabled task |

## 6. Data flow overview

```mermaid
sequenceDiagram
  autonumber
  participant U as User (browser)
  participant A as API
  participant DB as PostgreSQL
  participant Q as Redis/Celery
  participant W as AI worker
  participant P as Providers

  U->>A: POST /content/generate
  A->>A: authN, authZ, validate, quota + cost precheck
  A->>DB: insert content_project, generation_run (pending), background_job
  A->>Q: enqueue run_generation(job_id)
  A-->>U: 202 {job_id, run_id}
  U->>A: GET /jobs/{id}/events (SSE)
  Q->>W: run_generation
  loop each pipeline step
    W->>DB: step state = running
    W->>DB: retrieval (scoped by workspace + permissions)
    W->>P: LLM / embedding / search calls
    W->>DB: step output, usage, state = completed
    W-->>A: progress event (Redis pub/sub)
    A-->>U: SSE event
  end
  W->>DB: generated_draft + draft_version + evaluation + references
  A-->>U: SSE completed {draft_id}
```

## 7. Background processing architecture (Blueprint §15)

### 7.1 Technology

Celery 5 with Redis as broker (decision D-06). Alternatives considered: Dramatiq (simpler, fewer features), arq (async-native, smaller ecosystem), Temporal (excellent durability, heavy to operate). Celery is chosen for maturity, routing, rate limits, and operational familiarity; PostgreSQL holds authoritative job state so we are not dependent on Celery's result backend for correctness.

### 7.2 Queues and routing

| Queue | Tasks | Concurrency profile |
|---|---|---|
| `ingest` | parse, clean, segment, embed resources and samples | CPU + IO; prefork, moderate |
| `fetch` | URL retrieval for imports and research | IO; isolated network egress |
| `ai` | DNA analysis, generation, evaluation, refinement | IO-bound, long; separate pool so ingestion bursts never block writing |
| `research` | research orchestration (fan-out to `fetch`, then AI) | IO-bound |
| `maintenance` | re-embedding, purge jobs, usage rollups, export bundles | Low priority, scheduled via Celery beat |

### 7.3 Job state machine

```mermaid
stateDiagram-v2
  [*] --> pending
  pending --> running: worker picks up
  running --> succeeded
  running --> failed: non-retryable error or retries exhausted
  running --> retrying: retryable error
  retrying --> running: backoff elapsed
  pending --> cancelled: user cancels
  running --> cancelled: user cancels (cooperative)
  failed --> pending: user retries / reprocess
  succeeded --> [*]
  failed --> [*]
  cancelled --> [*]
```

- `background_jobs` row created in the same transaction as the domain row (transactional outbox pattern: an `enqueued_at` column plus a sweeper re-enqueues any `pending` job older than N seconds, so a crash between commit and enqueue never loses a job).
- `acks_late=True`, `task_reject_on_worker_lost=True`, visibility timeout above the longest task timeout.
- Each task is idempotent per `(job_id, step)`: completed steps are skipped on redelivery.
- Progress: `progress_pct`, `current_step`, `message` updated on the job row and published to `jobs:{job_id}` on Redis for SSE.
- Failures store a user-safe `error_code` and `error_message`, plus an internal `error_detail` (stack trace reference, never shown to users).
- Dead-letter: jobs that exhaust retries move to `failed` with `dead_lettered=true`; an admin view lists them; an alert fires if the dead-letter rate exceeds a threshold.
- Timeouts: soft time limit raises inside the task to allow cleanup; hard limit kills the process.
- Heartbeat: long tasks update `heartbeat_at`; a sweeper marks jobs with stale heartbeats as failed (`worker_lost`) and retries if safe.

### 7.4 Real-time updates

Server-Sent Events from `GET /api/v1/jobs/{id}/events` (decision D-11). SSE is one-directional, works through proxies, reconnects automatically with `Last-Event-ID`, and suits progress and token streaming. Clients fall back to polling `GET /jobs/{id}` if SSE is unavailable.

## 8. Frontend architecture (Blueprint §13)

### 8.1 Stack

| Concern | Choice | Why |
|---|---|---|
| Framework | Next.js (App Router), React, TypeScript strict | Required; App Router gives layouts, streaming, route-level code splitting |
| Styling | Tailwind CSS with design tokens as CSS variables | Required; tokens enable theming and consistency |
| Components | shadcn/ui (Radix primitives, copied into repo) | Accessible primitives, no runtime lock-in, fully customizable |
| Forms | React Hook Form + Zod | Required; Zod schemas shared with API types where possible |
| Server state | TanStack Query | Caching, retries, optimistic updates, pagination |
| API client | Generated from FastAPI OpenAPI (`openapi-typescript` + `openapi-fetch`) | Contract-driven types; CI fails on drift |
| Editor | Tiptap (ProseMirror) | Mature, extensible marks (citations, critic highlights, suggestion marks), good collaboration path later |
| Testing | Vitest + Testing Library (unit/component), Playwright (E2E), axe-core (a11y) | Modern, fast, CI-friendly |
| Package manager | pnpm with lockfile | Deterministic installs |

### 8.2 Structure

```
frontend/src/
├── app/
│   ├── (auth)/login, register, verify, reset/
│   ├── (app)/layout.tsx              # shell: sidebar nav, top bar, toasts, job tray
│   │   ├── dashboard/
│   │   ├── studio/[projectId]?/
│   │   ├── dna/ (overview, samples, layers/[layer], versions, test)
│   │   ├── resources/ (overview, documents, websites, research, references, collections/[id], [resourceId])
│   │   ├── research/ (new, [sessionId])
│   │   ├── library/
│   │   ├── settings/ (account, security, preferences, data, usage)
│   │   └── admin/skills/ (domains, skills, knowledge/[id], modes, retrieval-test)  # role-gated
│   └── api/ (none for business logic; only health)
├── components/ui/          # design-system primitives (Button, Input, Dialog, Toast, EmptyState, ...)
├── components/patterns/    # composed patterns (DataTable, FilterBar, StatusBadge, JobProgress, EvidenceList)
├── features/<area>/        # feature modules: components, hooks, queries, schemas per area
├── services/api/           # generated client + fetch wrapper (CSRF header, auth refresh, errors)
├── hooks/                  # cross-cutting hooks (useJobEvents, useDebounce)
├── lib/                    # utilities, formatters, constants
├── types/
└── styles/tokens.css
```

### 8.3 Auth on the client

- Session lives in httpOnly, Secure, SameSite=Lax cookies set by the API (decision D-05). JavaScript never sees tokens.
- Mutations send a CSRF token header (double-submit) read from a non-httpOnly cookie.
- `(app)` layout checks session server-side (call `/auth/me`) and redirects to login; this is UX only, the API enforces every rule.
- Admin routes are hidden for non-admins and also enforced by the API.

### 8.4 Design system principles

- Writing-workspace aesthetic: generous typography for content, restrained chrome, neutral palette with one accent, no decorative gradients.
- Tokens: type scale (12/14/16/18/20/24/30), spacing on a 4 px grid, semantic colors (`--surface`, `--text-muted`, `--accent`, `--danger`, `--success`, `--warning`), radii, shadows, focus ring.
- Every data view ships with loading (skeleton), empty (explains next action), and error (explains cause and retry) states.
- No control renders unless its backend capability exists; features behind flags are hidden, not disabled with fake affordances.
- Keyboard-complete, visible focus, ARIA via Radix, color contrast ≥ 4.5:1, reduced-motion respected.

### 8.5 Writing Studio layout

Three-pane responsive layout: brief and settings (left, collapsible), editor (center), intelligence panel (right, tabs: Progress, Critique, Sources, What informed this). On mobile the panes become tabs. Critic issues render as editor decorations anchored to text spans; accepting a suggestion is a single tracked transaction that creates a draft version.

## 9. Cross-cutting concerns

| Concern | Approach |
|---|---|
| Configuration | `pydantic-settings`; env-specific `.env` (never committed); `.env.example` documents every variable; startup validation fails fast |
| Logging | `structlog` JSON logs; request ID, user ID (hashed), workspace ID, job ID bound in context; redaction processor for known sensitive keys; content bodies never logged |
| Tracing | OpenTelemetry instrumentation for FastAPI, SQLAlchemy, httpx, Celery; exporter configurable |
| Errors | Sentry (or compatible) integration point, with PII scrubbing |
| Health | `/health/live` (process), `/health/ready` (DB, Redis, storage reachable; migrations at head) |
| Feature flags | Simple DB-backed flags per workspace for gradual rollout |
| Time | All timestamps `timestamptz` in UTC; client renders in user time zone |
| IDs | UUIDv7 primary keys (time-ordered, index-friendly, non-enumerable) |
