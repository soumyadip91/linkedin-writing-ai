# API Specification

**Status:** Phase 0 draft, awaiting approval
**Blueprint section covered:** 12 (API architecture)
**Style:** REST over HTTPS, JSON, versioned under `/api/v1`. FastAPI generates the OpenAPI 3.1 document, which is the contract for the generated frontend client. This document is the design-level specification; the OpenAPI document becomes the source of truth from Phase 1.

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Versioning | URI major version (`/api/v1`). Additive changes are non-breaking. Breaking changes require `/api/v2` for the affected router and a deprecation window, signalled with `Deprecation` and `Sunset` headers |
| Auth | httpOnly session cookies (`__Host-access`, `__Secure-refresh`) set by the API; CSRF header `X-CSRF-Token` required on all non-GET requests (double-submit) |
| IDs | UUIDv7 strings |
| Timestamps | RFC 3339 UTC |
| Pagination | Cursor-based: `?limit=25&cursor=<opaque>`; response `{ "items": [...], "next_cursor": "...", "has_more": true }`. `limit` max 100 |
| Filtering and sorting | Explicit query parameters per endpoint (no generic query language); `sort=-created_at` from an allowlist |
| Errors | RFC 9457 Problem Details: `{"type", "title", "status", "detail", "instance", "code", "errors"?: [{"field","message"}], "request_id"}`; stable machine `code` values (e.g. `resource_not_found`, `quota_exceeded`, `validation_error`, `ssrf_blocked`) |
| Not found vs forbidden | Resources in another workspace return `404`, never `403`, to avoid existence disclosure |
| Long-running work | `202 Accepted` with `{ "job_id", "status_url", "events_url", ... }`; never block a request on AI or ingestion |
| Idempotency | `Idempotency-Key` header accepted on POSTs that create jobs or resources; stored 24 h; replays return the original response |
| Rate limits | Token bucket per user and per IP in Redis; `429` with `Retry-After` and `RateLimit-*` headers |
| Request ID | `X-Request-ID` accepted or generated, echoed on every response and log line |
| Content limits | JSON body ≤ 1 MB (except pasted samples/notes ≤ 200 KB text fields); uploads via multipart ≤ configured max (default 25 MB) |

## 2. Endpoint catalogue

Legend: **Auth** = authentication required; **Role** = additional role; **Async** = returns a job.

### 2.1 Authentication and account

| Method | Path | Purpose | Notes |
|---|---|---|---|
| POST | `/auth/register` | Create user + personal workspace; send verification email | Rate-limited per IP; generic response to avoid account enumeration |
| POST | `/auth/verify-email` | Consume verification token | |
| POST | `/auth/login` | Email + password → session cookies | Progressive lockout; generic error |
| POST | `/auth/logout` | Revoke current session | |
| POST | `/auth/refresh` | Rotate refresh token → new access token | Reuse detection revokes the whole token family |
| GET | `/auth/me` | Current user, roles, workspace, profile status summary | |
| POST | `/auth/password/forgot` | Send reset email | Always 202 |
| POST | `/auth/password/reset` | Consume reset token, set password, revoke other sessions | |
| PUT | `/account/password` | Change password (requires current password) | |
| GET/PUT | `/account/profile` | Display name, headline, defaults, AI data preferences | |
| GET | `/account/sessions` · DELETE `/account/sessions/{id}` | List and revoke sessions | |
| POST · GET | `/account/exports` | **Async** full data export (202; verified email; one at a time; 3 a day) and the list of the caller's exports | |
| GET | `/account/exports/{id}/download` | Download a ready export (ZIP, owner only; kept 7 days) | |
| DELETE | `/account` | Account deletion: body `{password, confirm: "DELETE"}`; signs out everywhere at once, then a background job removes the workspace, stored files and the user (202) | |
| GET | `/account/usage` | Usage vs quota for the current period | |
| GET | `/dashboard` | Onboarding steps, recent drafts and research, DNA, resources, learning and usage summary in one call | |

### 2.2 Documents (Writing DNA sample files)

The master prompt lists `/documents` separately from `/resources`. Proposed meaning (decision D-13): `/documents` handles **writing-sample files** for the DNA; `/resources` handles the knowledge library. Both share the same upload, validation, and storage services internally.

| Method | Path | Purpose |
|---|---|---|
| POST | `/documents/upload` | Multipart upload of one or more sample files with `content_type`, `authorship`, optional `topic`. **Async** (extraction) |
| GET | `/documents` | List uploaded sample files with status |
| GET | `/documents/{id}` | File metadata, extraction status, derived writing examples |
| DELETE | `/documents/{id}` | Delete file and its derived samples |

### 2.3 Writing DNA

| Method | Path | Purpose |
|---|---|---|
| GET | `/dna/samples` · POST `/dna/samples` (paste text) · PATCH/DELETE `/dna/samples/{id}` | Manage writing examples (include/exclude from analysis, metadata) |
| POST | `/dna/analyze` | **Async** first analysis (fails with `insufficient_samples` if below minimum) |
| POST | `/dna/reanalyze` | **Async** new version from current samples; overrides preserved |
| GET | `/dna/profile` | Effective profile: status, current version, layers with observations, evidence, overrides applied |
| PUT | `/dna/profile` | Update explicit preferences (banned phrases, formatting rules, content rules) |
| PUT | `/dna/observations/{key}` | Accept, reject, or edit an observation (creates override) |
| GET | `/dna/versions` · GET `/dna/versions/{id}` · GET `/dna/versions/compare?a=&b=` | Version list, detail, field-level diff |
| POST | `/dna/test` | **Async** short generation on a topic showing applied profile elements |
| GET | `/dna/learning/proposals` · POST `/dna/learning/proposals/{id}/approve` · `/reject` | Review learned changes before a new version is created |
| GET | `/dna/export` | JSON + Markdown export |
| DELETE | `/dna` | Delete all DNA data (re-auth required) |

### 2.4 Resources

| Method | Path | Purpose |
|---|---|---|
| POST | `/resources/upload` | Multipart document upload with metadata, classifications, scope. **Async** |
| POST | `/resources/import-url` | `{url, classifications, scope, ...}`; URL policy checked synchronously (scheme, syntax), network checks in fetcher. **Async** |
| POST | `/resources/notes` | Create a manual note (processed synchronously for text, async for embedding) |
| GET | `/resources` | List with filters: `type`, `category_id`, `tag`, `collection_id`, `classification`, `status`, `q` (title), `sort`, pagination |
| GET | `/resources/{id}` | Detail: metadata, status, processing history, permissions, extracted text preview, segment count |
| PUT | `/resources/{id}` | Update title, description, metadata, category, tags, classifications, scope, notes |
| DELETE | `/resources/{id}` | Soft delete (`?permanent=true` for immediate hard delete) |
| POST | `/resources/{id}/restore` | Restore from trash |
| GET | `/resources/search` | `q`, `mode=keyword|semantic|hybrid`, filters, `limit`; returns passages with highlights, scores, provenance |
| POST | `/resources/{id}/reprocess` | **Async** rerun pipeline (e.g. after failure or model change) |
| GET | `/resources/{id}/usage` | Drafts and versions that used this resource, with passages |
| GET | `/resources/{id}/segments` | Paginated segments (for inspection) |
| GET | `/resources/{id}/file` | Short-lived presigned download URL |
| CRUD | `/resource-categories`, `/resource-tags`, `/resource-collections`, `/resource-collections/{id}/items` | Organisation |

### 2.5 Professional mastery

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/mastery/domains` | user | Domains with skill counts |
| GET | `/mastery/skills` | user | Skills, filter by domain |
| GET | `/mastery/knowledge` | user (approved only) / admin (all) | Knowledge items, filters: skill, kind, status, mode |
| POST | `/mastery/knowledge` | admin | Create item (status `draft`) |
| PUT | `/mastery/knowledge/{id}` | admin | New version (draft) |
| POST | `/mastery/knowledge/{id}/submit` · `/approve` · `/reject` · `/retire` | admin (`mastery.approve` for approve) | Workflow transitions; approver ≠ author enforced when more than one admin exists |
| GET | `/mastery/knowledge/{id}/versions` | admin | History |
| POST | `/mastery/retrieval-test` | admin | `{query, mode, k}` → ranked items with scores and reasons |
| CRUD | `/mastery/sources` | admin | Knowledge resources with rights records |
| CRUD | `/mastery/modes`, `/mastery/rubrics` | admin (read: user) | Writing modes and rubrics |
| POST | `/mastery/publish` | admin | **Async** chunk + embed approved versions, run regression suite |

### 2.6 Research

| Method | Path | Purpose |
|---|---|---|
| POST | `/research/run` | `{topic, depth, date_window?, project_id?, focus_questions?}` → **Async** session |
| GET | `/research` | History with filters |
| GET | `/research/{id}` | Session status and brief |
| GET | `/research/{id}/sources` | Sources with authority tier, fetch status, retrieval date |
| GET | `/research/{id}/claims` | Claims with status, quotes, linked sources; filter by status/type |
| POST | `/research/{id}/sources/{source_id}/save` | Save a source into Resources (classification chosen by user) |
| POST | `/research/{id}/rerun` | **Async** re-run with same parameters |
| DELETE | `/research/{id}` | Delete session |

### 2.7 Content (generation, evaluation, refinement)

| Method | Path | Purpose |
|---|---|---|
| POST | `/content/projects` · GET `/content/projects` · GET/PATCH/DELETE `/content/projects/{id}` | Writing projects |
| POST | `/content/recommend-mode` | Synchronous fast-model call (≤ 5 s) → mode suggestion with rationale |
| POST | `/content/generate` | `{project_id?, topic, mode, content_type, audience, tone, research: {enabled, depth, session_id?}, resource_scope, angles_first, max_refinement_cycles}` → **Async** run |
| POST | `/content/runs/{run_id}/select-angle` | Continue an `angles_first` run with the chosen angle |
| GET | `/content/{draft_id}` | Draft with current version, evaluation, references |
| GET | `/content/{draft_id}/versions` · GET `/content/{draft_id}/versions/{vid}` · POST `/content/{draft_id}/versions` (save user edit) · POST `/content/{draft_id}/versions/{vid}/restore` | Version history |
| GET | `/content/{draft_id}/provenance` | DNA version, PWM items, resource passages, research claims used |
| POST | `/content/evaluate` | `{draft_version_id}` or `{text, mode, content_type}` → **Async** evaluation |
| POST | `/content/refine` | `{draft_version_id, scope: "auto"|"spans", spans?, instruction?}` → **Async** refinement |
| POST | `/content/{draft_id}/representative` | Mark/unmark as representative (creates/removes a writing example) |
| GET | `/content/{draft_id}/export?format=linkedin_text|markdown|docx` | Export (docx V1) |
| GET | `/content/history` | Generation runs with status and cost summary |

### 2.8 Feedback and library

| Method | Path | Purpose |
|---|---|---|
| POST | `/feedback` | `{target_type, target_id, kind, value}`; creates learning events where applicable |
| GET | `/library` | Unified list of projects, drafts, research briefs with filters (`type`, `status`, `q`, date range) |
| DELETE | `/library/{id}` | *Not implemented (Phase 8 decision):* the Library deletes through each type's own endpoint (`DELETE /content/{id}`, `/content/projects/{id}`, `/research/{id}`), so ownership checks and side effects stay in one place |

### 2.9 Jobs

| Method | Path | Purpose |
|---|---|---|
| GET | `/jobs/{id}` | Status, progress, current step, error (user-safe) |
| GET | `/jobs/{id}/events` | SSE stream: `progress`, `step`, `token` (draft streaming), `completed`, `failed`; supports `Last-Event-ID` |
| POST | `/jobs/{id}/cancel` | Cooperative cancel |
| GET | `/jobs` | Current user's active and recent jobs |

### 2.10 Admin and operations

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/admin/jobs?status=failed&dead_lettered=true` | admin | Failed and dead-lettered jobs (no user content) |
| POST | `/admin/jobs/{id}/retry` | admin | Retry |
| GET | `/admin/usage` | admin | Aggregated AI cost and usage |
| GET | `/health/live` · `/health/ready` | none | Liveness, readiness |

## 3. Representative schemas

### 3.1 `POST /content/generate` request

```json
{
  "project_id": "0193b1e2-…",
  "topic": "Why most AI pilots in mid-size companies stall after the demo",
  "mode": "thought_leadership",
  "content_type": "linkedin_post",
  "audience": { "description": "COOs and heads of operations at 200–2,000 person companies", "expertise": "intermediate" },
  "tone": { "formality": "default", "adjustments": ["more direct"] },
  "research": { "enabled": true, "depth": "standard" },
  "resource_scope": { "mode": "auto", "collection_ids": [], "resource_ids": [] },
  "angles_first": false,
  "max_refinement_cycles": 1,
  "length": { "target_words": [150, 260] }
}
```

### 3.2 `202 Accepted`

```json
{
  "job_id": "0193b1e2-…",
  "run_id": "0193b1e2-…",
  "status": "pending",
  "status_url": "/api/v1/jobs/0193b1e2-…",
  "events_url": "/api/v1/jobs/0193b1e2-…/events",
  "estimated_cost_usd": 0.42,
  "quota_remaining": { "generations": 37 }
}
```

### 3.3 SSE events

```
event: step
id: 7
data: {"step":"research","status":"running","message":"Fetching 9 sources","progress_pct":35}

event: token
id: 58
data: {"step":"draft","text":"Most AI pilots don't fail in the demo. "}

event: completed
id: 140
data: {"draft_id":"…","version_id":"…","revision_status":"ready"}
```

### 3.4 Search result passage

```json
{
  "resource_id": "…",
  "segment_id": "…",
  "title": "2026 State of Operations Report",
  "heading_path": "Findings > Automation",
  "page": 14,
  "text": "…",
  "highlight": "…<mark>pilot</mark>…",
  "scores": { "fused": 0.031, "vector_rank": 2, "keyword_rank": 5, "rerank": 0.87 },
  "source": { "type": "document", "url": null, "published_at": "2026-03-01" }
}
```

## 4. Authorization matrix (summary)

| Resource | Owner workspace member | Other user | Admin | Support |
|---|---|---|---|---|
| Resources, samples, DNA, drafts, research, feedback | Full (role `owner`/`editor`); read (`viewer`, future) | 404 | No content access by default; break-glass access requires a ticket reference and is audited | Metadata only (status, error codes), no content |
| PWM (approved) | Read | Read | Full | Read |
| PWM (draft/in review) | — | — | Full | — |
| Jobs | Own | 404 | Metadata of all | Metadata of all |
| Audit logs | Own security events (logins, exports) | — | All | Read |

## 5. Rate limits (initial defaults, configurable)

| Scope | Limit |
|---|---|
| Login per IP | 10/min, 100/h; per account 5 failures → 15 min lockout with exponential growth |
| Register per IP | 5/h |
| General API per user | 300/min |
| Search per user | 60/min |
| Generation start per user | 10/min and plan quota per month |
| Research start per user | 5/min and plan quota per month |
| URL import per user | 30/min |
| Upload per user | 60/h, total storage quota per plan |
