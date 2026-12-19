# Performance: targets, measurements and findings

**Measured:** 18 December 2026 (Phase 9). Raw Locust output is written to `backend/tests/perf/results/`
(git-ignored); the numbers below are copied from those files.

## 1. Targets (PRD §6)

| NFR | Target | Result | Status |
|---|---|---|---|
| NFR-1 | CRUD p95 < 300 ms, p99 < 800 ms at 50 req/s | p95 **110 ms**, p99 **300 ms** at 50.2 req/s, 0 failures | Met |
| NFR-2 | Hybrid search p95 < 800 ms at 100k segments (excluding rerank) | p95 **300 ms**, p99 370 ms, 0 failures | Met |

## 2. Method and environment

- **Machine:** one 4 vCPU / 15 GB container running PostgreSQL 16.16 + pgvector 0.8.7, Redis 7, the API
  (uvicorn, 2 workers) and the load generator together, so the load generator competes for the same CPUs. The
  reference deployment gives the API and database their own machines; these numbers are a conservative bound,
  not a capacity plan.
- PostgreSQL settings for the run: `shared_buffers=2GB`, `effective_cache_size=6GB`, `work_mem=16MB`,
  `random_page_cost=1.1`, `effective_io_concurrency=200` (managed providers set comparable values per plan).
- **Server:** `tests/perf/server.py` builds the real application (`create_app()`), refusing to run unless
  `APP_ENV=test` and the database name ends in `_e2e` or `_perf`. The only substitution is the embedding
  provider (a deterministic hashing double), so no paid API is called; query embedding time at the provider
  (tens of milliseconds) is therefore not included. Rate limiting is off so the load generator is not throttled.
- **Data:** `tests/perf/seed.py` creates 50 accounts through the public API (register, verify, samples, notes,
  drafts). `tests/perf/bulk_segments.py` adds 100,000 passages with 1024-dimension vectors to one account's
  library, then rebuilds the HNSW index and runs `ANALYZE`. Passage text is built from the professional-mastery
  vocabulary so full-text matching has realistic selectivity. Vectors are random: this measures speed, not
  relevance (relevance is covered by the golden-set tests).
- **Load:** `tests/perf/locustfile.py`.
  - `CrudUser`: 49 signed-in users at one request per second each (dashboard, library, library search, a
    draft, profile, DNA profile and samples, resources, usage, profile update).
  - `SearchUser`: 4 concurrent users searching the 100k-passage library (hybrid 3 : keyword 1, 0.5–1 s think
    time); a hybrid response that did not run in hybrid mode counts as a failure.
  - Statistics are reset after ramp-up (`--reset-stats`), after a warm-up run.

## 3. Findings and fixes

The first search measurement missed the target (hybrid p50 1,000 ms, p95 about 1,500 ms). Three causes, each
confirmed with `EXPLAIN ANALYZE` as the application's role (row-level security applied):

1. **Vector search ranked every vector.** With a join to `resources` between the HNSW index and the `LIMIT`,
   PostgreSQL computed the distance for every vector in the workspace (780 ms). The resource filters
   (permissions, deletion, collection) are now resolved to an id array first, and the vector query filters only
   its own columns, so the index feeds `ORDER BY ... LIMIT` directly: **6 ms**.
2. **The full-text GIN index can never be used under row-level security.** Only *leakproof* operators may be
   evaluated before an RLS policy, and `@@` (`ts_match_vq`) is not leakproof, so PostgreSQL cannot use the GIN
   index on `resource_segments.tsv` for the application role. Joined with `resources` (whose RLS clause makes the
   planner expect one row), the keyword query became a nested loop over every segment. Filtering by the same id
   array gives a parallel scan instead: 257 ms → about 125 ms. Making `ts_match_vq` leakproof needs a superuser
   and would weaken the guarantee, so it was not done.
3. **Generic plans.** After five executions of a prepared statement PostgreSQL may switch to a generic plan that
   cannot see the id array, and walked the whole workspace index (538 ms vs 123 ms). The keyword query sets
   `plan_cache_mode = force_custom_plan` for its transaction (about 1 ms of planning).

A product rule removed the largest remaining cost: the any-term (OR) fallback, which matches most of a large
library and ranks all of it (540 ms), now runs only when semantic search is unavailable or returned nothing, or
in keyword-only mode. In hybrid mode the semantic list already supplies recall. This is covered by
`test_any_term_fallback_only_when_semantic_recall_is_missing`.

Single-user latency after the fixes (100k passages): hybrid 151 ms, keyword 153 ms, semantic 26 ms (medians).

## 4. Results

### NFR-2: search, 100k passages, 4 concurrent users, 2 minutes

| Request | Count | p50 | p95 | p99 | Max |
|---|---|---|---|---|---|
| Hybrid search | 380 | 180 ms | **300 ms** | 370 ms | 407 ms |
| Keyword search | 126 | 170 ms | 380 ms | 480 ms | 550 ms |
| Before the fixes, hybrid | | 1,000 ms | ~1,500 ms | | |

### NFR-1: CRUD, 50.2 requests/s, 4 minutes, 11,845 requests, 0 failures

| Endpoint | p95 | p99 |
|---|---|---|
| `GET /api/v1/dashboard` | 140 ms | 240 ms |
| `GET /api/v1/library` (incl. text filter) | 96 ms | 490 ms |
| `GET /api/v1/content/{draft_id}` | 99 ms | 200 ms |
| `GET /api/v1/resources` | 100 ms | 250 ms |
| `GET /api/v1/auth/me` | 92 ms | 190 ms |
| `GET /api/v1/dna/profile` | 97 ms | 160 ms |
| `GET /api/v1/dna/samples` | 90 ms | 170 ms |
| `GET /api/v1/account/usage` | 88 ms | 190 ms |
| `PUT /api/v1/account/profile` | 82 ms | 190 ms |
| **All requests** | **110 ms** | **300 ms** |

The aggregate includes 30 sign-ins still in flight after the statistics reset (p50 1.8 s): password hashing
(Argon2id) is deliberately slow and is not a CRUD operation.

## 5. Reproduce

```bash
cd backend
# 1. A database named *_e2e or *_perf, migrated; the e2e server (frontend/e2e) on :8100 for seeding.
uv run python -m tests.perf.seed --users 50          # talks to the e2e server on :8100
DATABASE_URL=... uv run python -m tests.perf.bulk_segments --segments 100000
# 2. The perf server
APP_ENV=test EMAIL_BACKEND=memory RATE_LIMIT_ENABLED=false LOG_LEVEL=WARNING DATABASE_URL=... REDIS_URL=redis://127.0.0.1:6379/13 \
  uv run uvicorn tests.perf.server:create --factory --workers 2 --port 8200 --no-access-log
# 3. Load (warm up once first)
uvx locust -f tests/perf/locustfile.py --headless -H http://127.0.0.1:8200 -u 4 -r 4 -t 2m --csv tests/perf/results/search SearchUser
uvx locust -f tests/perf/locustfile.py --headless -H http://127.0.0.1:8200 -u 50 -r 10 -t 4m --reset-stats --csv tests/perf/results/crud CrudUser
```

## 6. Limits of these measurements

- One shared machine; not the reference deployment. **Repeat both runs on staging** before launch, against a
  copy of staging with synthetic data only.
- Query embedding latency at the provider and reranking are excluded (NFR-2 excludes rerank by definition).
- Random vectors exercise the HNSW index realistically for speed but not for result quality.
- Search concurrency was 4 simultaneous searches; at MVP scale (≈150 monthly active users) that is above the
  expected peak. Above it, the keyword scan is the first thing to grow (linear in a workspace's passages, about
  125 ms per 100k on this machine).
