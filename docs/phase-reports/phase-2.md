# Phase 2 report: Resources

**Date:** 15 December 2026 · **Branch:** `phase-2-resources` (based on `phase-1-foundation`, PR #1, not yet merged) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 2, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md).

## 1. Summary

Phase 2 delivers the resource library. Users bring their own knowledge into it, and later phases read from it.

| Area | What exists now |
|---|---|
| Ingestion | Upload PDF, Word (.docx), text and Markdown files up to 25 MB. Import public web pages by URL. Write notes. Duplicates are detected by content hash and by normalised URL (tracking parameters removed). Per-workspace quotas cap resource count (2,000) and storage (5 GB). |
| Upload safety | The extension must match the file's actual bytes, so polyglots and disguised binaries are rejected. Macro-enabled Office files, zip bombs (entry count, expanded size, compression ratio) and DOCX files with DTDs or entities are refused. The upload size is enforced before the multipart body is parsed. |
| Parsing | PDFs are parsed in a separate `python -I` process with memory and CPU limits and a wall-clock timeout. DOCX headings and tables are preserved as Markdown. Text encoding is detected. For HTML, visually hidden elements (`display:none`, `hidden`, `aria-hidden`, scripts) are stripped before article extraction (trafilatura). |
| Cleaning | Applied to every extracted text: Unicode NFC, zero-width and bidi control characters removed, HTML comments removed, control characters removed, hyphenation across line breaks repaired, whitespace normalised. This also removes common prompt-injection carriers. |
| Segmentation | Structure-aware: headings, then paragraphs, then sentences. Segments target 450 tokens (maximum 600) with about 12% overlap within a section. A new section starts a new segment. Each segment keeps its heading path, page number and character offsets into the stored canonical text. |
| Classification | AI suggestions for category, usage classification (with confidence), tags, language and a one-line summary, using the fast model on a delimited, untrusted sample. Suggestions are never applied automatically. The default classification is `general_reference`, which is least privileged. When text generation is not configured, no suggestions are shown and none are invented. |
| Embeddings | Voyage `voyage-4` at 1,024 dimensions, stored with pgvector (HNSW, cosine). A contextual header (title > heading path) is added to the embedding input only. Every call is metered in `ai_usage`. |
| Search | Keyword search (PostgreSQL full text: all-terms matches first, then any-term matches to fill), semantic search (HNSW with `hnsw.iterative_scan = relaxed_order` so filters do not starve results) and hybrid search fused with Reciprocal Rank Fusion (k = 60). A per-resource cap keeps results diverse. When semantic search is unavailable, the response says so. |
| Permissions | Each resource has a usage permission: a scope, allowed intelligence systems and excluded systems. Defaults follow INTELLIGENCE.md §4.2. `retrieve_for_system()` is the only entry point later phases may use to put passages into a prompt, and it enforces the permission in SQL. |
| Library management | Edit title, description, notes, category, tags, collections (nested, with cycle prevention) and bibliographic metadata. Workspace categories sit alongside 9 system categories. Soft delete with restore (blocked if it would create a duplicate), and permanent delete that also removes the stored objects. Reprocess. Processing history per stage. Passage viewer. Download of the original through an attachment-only response. |
| URL fetching | SSRF-safe fetcher (§3). Snapshots are stored privately and processing runs from the snapshot, never from a live page. |
| Storage | Private object storage. Local disk in development; S3-compatible storage in production (enforced at start-up) with SSE-AES256 and short-lived SigV4 presigned downloads with `Content-Disposition: attachment`. Keys are random and namespaced by workspace. |
| Frontend | Resources section: library with search, filters, pagination, trash, collections and tags; add panel (upload, URL import, note); detail page (status with live polling, suggestions, details, usage permissions, passages, history, usage, delete and restore); passage search page with mode selection. |

**Processing flow.** A file or note is stored, then processed by `resources.process` on the `ingest` queue. A URL is first fetched by `resources.fetch_url` on the `fetch` queue, which stores the snapshot and queues processing. Each stage commits its own status:

`pending → (fetching) → extracting → classifying → segmenting → embedding → ready`

A failure sets `failed` with a user-safe message and a `retryable` flag. When embeddings are not configured, the resource is marked `failed / embedding_not_configured / retryable`. Its passages are already stored and keyword-searchable. The UI labels this case "Keyword search only" and offers **Process again**.

## 2. Test and check results (run on 15 December 2026)

All results below come from actual runs in the build environment: PostgreSQL 16.15 with pgvector 0.8.7, Redis 7.0.15, Python 3.13.18 and Node 22.23.5.

| Check | Result |
|---|---|
| Backend tests (`uv run pytest`) | **209 passed**, 2 deselected (live provider tests that need API keys) |
| Backend lint (`ruff check`, `ruff format --check`) | Clean, 93 files |
| Backend types (`mypy --strict app`) | Clean, 70 files |
| Migrations | `0001 → 0002` upgrade, downgrade to base and upgrade again succeed; `alembic check` reports no drift |
| Tenant isolation | The RLS coverage test automatically covers all 13 new tables. Every resource table has forced RLS; categories have a read policy for system rows plus own-workspace write policies |
| SSRF suite (`tests/security/test_ssrf.py`) | **72 passed** (§3) |
| Frontend tests (`vitest`) | **27 passed** (7 new: helpers and the add-resource form) |
| Frontend lint, typecheck, production build | Clean; `/resources`, `/resources/[id]` and `/resources/search` build |
| Real worker | A Celery worker on the real Redis broker processed a note created through the API, end to end |
| Browser walkthrough | Playwright against `next start`, uvicorn and a Celery worker: sign in, add a note, see it processed with the "Keyword search only" state, view the library and find the passage on the search page |

New backend test files:

- `tests/unit/test_resource_ingestion.py` (35 tests): sniffing, extraction, cleaning, segmentation, suggestions and permission defaults.
- `tests/unit/test_storage_and_embeddings.py` (9 tests): local storage traversal guard, S3 against moto, and the Voyage adapter against a mock transport.
- `tests/integration/test_resource_pipeline.py` (11 tests): the full pipeline with a deterministic embedding double, hybrid search, cross-workspace search isolation, retrieval-gateway permissions, the collection scope, and URL import success and failure.
- `tests/api/test_resources_api.py` (11 tests): validation, ownership (404 on every route for another workspace's resource), the permission audit, lifecycle, filters, taxonomy and CSRF.
- `tests/retrieval/` (1 test plus 1 live test): the golden set.

### Retrieval baseline (golden set)

The golden set is `backend/tests/retrieval/golden_set.json`, version 1. It has 6 synthetic documents with headed sections and 20 queries. Some queries use the documents' own words; others paraphrase.

| Mode | hit@1 | recall@5 | section@5 | MRR | Notes |
|---|---|---|---|---|---|
| keyword | 1.00 | 1.00 | 0.50 | 1.00 | Measured. The test fails below hit@1 0.90 or recall@5 0.95 |
| semantic | not measured | | | | Needs `VOYAGE_API_KEY`; run `VOYAGE_API_KEY_LIVE=… uv run pytest -m live tests/retrieval -s` |
| hybrid | not measured | | | | Same |

- **section@5 is 0.50.** The documents' sections are short (60–90 tokens), so neighbouring sections share a segment, and the segment's heading path names only its first section.
- **The corpus is small and easy.** Treat these numbers as a regression guard, not as a quality claim. The semantic and hybrid baselines must be recorded once a key is available.

## 3. SSRF protections and how they are tested

Each item below has at least one dedicated test.

- **Schemes and credentials.** Only `http` and `https` are allowed (`file`, `gopher`, `ftp` and `javascript` are rejected). URLs that contain credentials are rejected, including the `example.com@evil.com` form.
- **Ports.** Only an allowlist is accepted, 80 and 443 by default.
- **IP literals.** Blocked IP literals, in every legacy form:
  - Decimal, hex and octal IPv4, and the short form `127.1`.
  - IPv4-mapped IPv6, 6to4, Teredo and NAT64.
  - Loopback, RFC 1918, link-local including `169.254.169.254`, CGNAT, unique-local IPv6, multicast, broadcast, benchmarking and reserved ranges.
- **Internal host names.** `localhost`, `.local`, `.internal`, `.localhost` and `.home.arpa` are blocked.
- **DNS checks.** DNS is resolved in the fetcher, and the request is refused if **any** answer is non-public. This covers DNS rebinding to the metadata address.
- **IP pinning.** The fetcher connects to the validated IP, sends the original `Host` header and TLS SNI, and verifies the certificate against the original name. Environment proxies are ignored, so pinning cannot be undone.
- **Redirects.** Followed manually, at most 5, and each hop is re-validated. Redirects to private IPs, internal names or `file:` are blocked, and redirect loops stop.
- **Limits.** Connect timeout 5 s and total 20 s. The 10 MB cap is checked against the declared length and against the decoded stream, which catches gzip bombs.
- **Content types.** Only HTML, PDF, plain text and Markdown are accepted.
- **robots.txt.** A disallow is honoured. A 5xx or unreachable robots.txt means "try later", following RFC 9309.
- **Status mapping.** 401, 402 and 403 map to `paywalled_or_login`. 404 and 410 map to `not_found`. 429 and 5xx are retryable.

## 4. Acceptance criteria (ROADMAP Phase 2 exit)

| Criterion | Status |
|---|---|
| PDF and URL ingested, classified, searchable | **Met.** PDF and URL pipelines are tested end to end. Classification is suggestion-only, and confirmed by the user through the UI or API. Suggestions need `ANTHROPIC_API_KEY`; their parsing and validation are unit-tested, but a live classification call was not run here |
| Permission filters proven | **Met.** Gateway tests cover allowed systems, exclusions winning over explicit selection, `general_reference` used only when explicitly selected, the collection-only scope, deleted resources and unknown systems |
| Failure states visible | **Met.** Every failure has a code, message, retryable flag and history row, shown on the detail page with **Process again** where it helps |
| Retrieval golden-set baseline recorded | **Partly met.** The keyword baseline is recorded and enforced. Semantic and hybrid baselines are pending a Voyage key (live test provided) |

## 5. Incomplete work, limitations and decisions taken

- **Usage history** is a scaffold. The endpoint and UI exist and say that recording starts with generation in Phase 6, where `resource_generation_references` will be added.
- **`selected_projects` scope** is reserved and rejected with `scope_unavailable` until projects exist in Phase 6.
- **Reranking** (`rerank-3`) is implemented in the Voyage adapter but not used by search yet, because rerank calls are not metered yet. It will be added together with metering when generation needs it.
- **MMR diversification** is approximated by a per-resource passage cap. True MMR over vectors is deferred.
- **Scanned PDFs** (no text layer) are rejected with a clear message. OCR is not in scope for the MVP.
- **Token counts** are a provider-neutral estimate. `tiktoken` could not download its encodings in this environment, and Voyage counts tokens server-side anyway; the metered numbers come from the provider.
- **Orphaned objects.** Objects left behind after a crash between storage and commit are harmless and private. A maintenance sweep to remove them is not built yet.
- **Embedding failure state.** Without a Voyage key, resources show "Keyword search only" (status `failed` with a retryable code) rather than `ready`. This keeps the state honest and makes reprocessing explicit once a key is added.
- **Docker Compose `full` profile** gained a shared `objects` volume for the API and worker. It was not run, because there is no Docker daemon in the build environment (unchanged from Phase 1).

## 6. Configuration added

All new settings are listed in `backend/.env.example`:

- `VOYAGE_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`.
- `STORAGE_BACKEND` (`local` or `s3`; `s3` is required in staging and production), `STORAGE_LOCAL_DIR`, `S3_BUCKET`, `S3_REGION`, `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`.
- Upload and parser limits.
- Fetcher user agent, allowed ports and robots policy.

**Database requirement:** pgvector **0.8 or newer**, for iterative index scans. The `pgvector/pgvector:pg16` image used by Compose and CI ships it.

## 7. Files

- **Backend:**
  - `app/models/resources.py`
  - migration `20261215_0002_resources_library.py`
  - `app/domain/storage/`
  - `app/domain/fetcher/` (`policy.py`, `client.py`)
  - `app/domain/resources/` (`files`, `extract`, `pdf_worker`, `clean`, `segment`, `classify`, `permissions`, `pipeline`, `search`, `service`)
  - `app/ai/providers/voyage_provider.py`
  - embedding metering in `app/ai/metering.py`
  - `app/api/v1/resources.py`
  - the tests listed above
- **Frontend:**
  - `src/lib/resources.ts`
  - `src/components/resources/*`
  - `src/components/ui/{badge,select,textarea}.tsx`
  - `src/app/(app)/resources/**`
  - navigation and dashboard copy
  - regenerated `openapi.json` and `schema.d.ts`
- **Infrastructure and docs:** `docker-compose.yml` (objects volume), `backend/Dockerfile` (writable data directory), `.gitignore`, `README.md`, `docs/ROADMAP.md`, this report.
