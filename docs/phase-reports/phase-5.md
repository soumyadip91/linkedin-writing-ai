# Phase 5 report: Research Intelligence

**Date:** 16 December 2026 · **Branch:** `phase-5-research` (stacked on `phase-4-professional-mastery`, PR #4, which is stacked on PRs #3, #2 and #1; none are merged yet) · **Scope:** [ROADMAP.md](../ROADMAP.md) Phase 5, with decisions D-01 to D-16 as approved in [DECISIONS.md](../DECISIONS.md) (D-07: Tavily as the first search provider).

## 1. Summary

Phase 5 delivers Research Intelligence (RIN) and the Research Studio. A user gives a topic, optional questions, a depth and a date window. The system plans searches, searches the web, picks sources, reads them through the SSRF-safe fetcher, extracts claims, **verifies every quote against the stored source text in code**, groups claims across sources, assigns each claim a status by fixed rules, and writes a brief in which every point cites real claims.

The guiding rule is that the model proposes and code decides. The model suggests claims and quotes. Code decides whether a quote exists, whether sources are independent, whether values conflict, and which links appear in the brief.

| Area | What exists now |
|---|---|
| Search adapter (D-07) | A `SearchProvider` interface with a Tavily implementation (`POST /search`, bearer key, basic depth, `max_results` ≤ 20, `time_range` from the date window, `include_published_date`). Provider errors map to clear codes (rejected key, rate limit, outage, timeout). Search returns candidate URLs only: snippets are never used as evidence. |
| Query planning | `research_plan` (fast model) proposes diverse queries (statistics, primary sources, analysis, counterpoints, recent developments). Code validates and de-duplicates them, and always searches the user's own topic first. If AI planning fails, queries are built from the user's own words, and the plan records which path was used. |
| Source selection | Results are de-duplicated by normalised URL. Unsafe URLs (private addresses, other schemes) are rejected before any request. Each owner domain contributes at most two sources. Candidates are ranked by authority tier, search rank and recency. Depth presets: quick (3 queries, about 6 sources), standard (6, about 12), deep (12, about 25). |
| Authority tiers | T1 primary or official (government, intergovernmental, academic, central banks, peer-reviewed publishers, established institutes); T2 established publications and research firms; T3 general (default); T4 user-generated platforms. Every source stores the reason for its tier, shown in the UI. |
| Fetch and storage | Sources are read through the Phase 2 `SafeFetcher` (DNS pinning, redirect re-validation, robots.txt, size and time caps), 4 at a time. The raw snapshot and the cleaned text are stored in object storage. Hidden HTML (for example a `display:none` instruction) is stripped before the text reaches the model. A source that cannot be read is listed with its reason. |
| Claim extraction | `extract_claims` (fast model, structured output) returns up to 12 claims per source with type (fact, statistic, quote, interpretation, hypothesis, opinion), a verbatim quote, value and unit for statistics, the period the claim refers to, and entities. Page text is passed as delimited untrusted data. |
| Quote verification | Every quote is located in that source's stored text after normalisation (quotes, dashes, whitespace, case), with a 20-character minimum. Its character offsets are stored, and a database CHECK requires offsets for every verified quote. A quote that is not found makes that evidence **unverified**. |
| Corroboration and status | Claims are grouped deterministically (content-word overlap; statistics only with the same unit). Status rules use verified evidence only: **conflicting** when verified values differ by more than 20%; **outdated** when the newest dated verified source is over three years old; **supported** with two independent owners or one T1 source; **single source** otherwise; **unverified** when no quote was found. Sanity flags mark percentages out of range, future dates and statistics missing a value or unit. |
| Brief | `research_synthesis` writes the summary, key findings, perspectives, arguments, content angles and open questions, each citing claim IDs. Code drops any item citing unknown or unverified claims (and counts them). Unverified claims are never sent to the synthesis model. Statistics, conflicts and the source list come from stored rows. The Markdown is rendered in code: page text cannot inject links or HTML, and every link is the stored URL of a source that was read. If synthesis fails or is unusable, a deterministic brief is built from the claims and says so. |
| Jobs | One `research.run` job on the `research` queue. Progress is visible as each stage runs. Cancel works before and during a run. A retry first removes the earlier attempt's rows and stored objects. Failures leave an honest status and message. |
| Cost and quotas | Each search call is recorded in `ai_usage` (`task=web_search`, `search_calls=1`, cost from `SEARCH_COST_PER_CALL_USD`), and the session keeps a running search count and cost. Model calls go through the existing metering and per-request cost ceiling. Limits: 5 starts per minute per user, `RESEARCH_MAX_ACTIVE_RUNS` (2) concurrent runs and `RESEARCH_MAX_RUNS_PER_MONTH` (60) per workspace. |
| Isolation | All five tables carry `workspace_id` with FORCE row-level security. Another workspace's session IDs return 404 on every endpoint. Research is never written to Writing DNA or Professional Writing Mastery. A source reaches the library only when a user clicks **Save to resources**. That copies the stored snapshot into a new resource classified as a research reference, so deleting either side leaves the other intact. |
| API | `GET /research/status`, `POST /research` (202), `GET /research`, `GET /research/{id}`, `GET /research/{id}/sources`, `GET /research/{id}/claims` (status and type filters, quote context), `POST /research/{id}/cancel`, `POST /research/{id}/rerun`, `POST /research/{id}/sources/{source_id}/save`, `DELETE /research/{id}` (also deletes stored objects). Starting, cancelling, saving and deleting are audited. |
| Research Studio UI | `/research`: availability (names the missing key), start form, monthly usage and history with live status. `/research/{id}`: progress bar while running; claim-status overview; **Brief** tab (claim chips jump to the claim, statistics table from stored values, copy or download Markdown); **Claims** tab (filters, each quote highlighted in its source context, green when found and struck through in red when not, with tier and date); **Sources** tab (tier and reason, read status, claim count, the query that found it, save to library). |

## 2. Test and check results (run on 16 December 2026)

All results below were produced in this session.

| Check | Result |
|---|---|
| Backend tests (`pytest`, full suite) | **340 passed**, 2 deselected (live-provider tests that need API keys) |
| New research tests | 46 in total. Unit (31): owner domain, authority tiers, claim parsing, quote verification, clustering, every status rule, sanity flags, synthesis validation, Markdown rendering (no injected links or HTML, stored URLs only), deterministic brief, planning, source selection (duplicates, per-owner cap, private address and scheme rejection), Tavily request shape and error mapping. Pipeline (5): a full run over seven fake web pages that produces every status, checks that each verified quote sits at its stored offsets, that the brief cites only real verified claims and links only to fetched sources, and that search calls are metered; synthesis failure giving a labelled deterministic brief; plan failure falling back to the user's words; a rejected search key failing clearly after one call; an extraction outage that is retried and starts clean. API (10): 503 when not configured, status, validation and unverified email, active and monthly quotas, isolation (404 on all 7 session endpoints), claim filters, save to resources (copy, duplicate and unread source refused, audited), rerun, cancel, delete (rows and stored objects removed). |
| `ruff check`, `ruff format --check` | Clean |
| `mypy app` | No issues (100 files) |
| Alembic | Upgrade, downgrade to 0004 and re-upgrade are clean; `alembic check` reports no drift; RLS enabled on all five tables |
| Frontend `lint`, `typecheck` | Clean |
| Frontend tests (`vitest`) | **45 passed** (6 new in `research.test.ts`) |
| Frontend `build` | Succeeds; new `/research` and `/research/[id]` routes |
| Browser walkthrough (Playwright, real API and web app) | With no keys configured, the Research page names both missing keys and offers no start button. To exercise the results UI, one session was run on the local development database through the real pipeline with the test doubles (fake search, fake web pages, fake model; a throwaway script, not committed). The brief, claims and sources tabs rendered with no console errors. Claim chips jumped to the claim. The unverified filter showed the invented quotes struck through. The unreadable source showed "paywalled or login". **Save to resources** created the library item. |

## 3. Acceptance criteria (ROADMAP Phase 5 exit, Workflow D standalone)

| Criterion | Status | Evidence |
|---|---|---|
| Search provider adapter | Met, not run live | Tavily adapter tested against a mock transport; see §4.1 |
| Query planning | Met | AI plan validated in code, with a deterministic fallback; both tested |
| Fetch via fetcher | Met | `SafeFetcher` with its SSRF suite from Phase 2; private address rejected before any request in tests |
| Claim extraction | Met | Structured output, validated and capped |
| Quote verification | Met | Located in the stored text in code; offsets stored and checked in tests |
| Corroboration and statuses | Met | All five statuses produced by the pipeline test and unit-tested rule by rule |
| Brief | Met | Validated references, code-rendered Markdown, deterministic fallback |
| History, rerun, delete | Met | API tests |
| Save to resources | Met | API test and walkthrough |
| Research Studio UI | Met | Two routes, walkthrough |
| **Every claim links to a stored source and verified quote** | Met | Every claim has evidence rows pointing at stored sources. Every verified quote is at its stored offsets (`test_full_run_verifies_quotes_and_applies_status_rules`). |
| **Unverified claims are labelled** | Met | Status `unverified`, kept out of the brief's findings, listed under "Unverified (do not use as fact)", red in the UI |

## 4. Incomplete work, limitations and decisions taken

1. **Tavily and the AI layer were not called live.** This environment's network does not allow `api.tavily.com`, and no keys are configured. The adapter follows Tavily's current documented request shape (checked on 16 December 2026), and its parsing and error mapping are tested with a mock transport. **The first live run should be watched** for response-shape surprises and for the quality of extracted claims and quotes.
2. **Tavily's plan-limit status codes are not mapped individually.** Any non-200 status other than 401, 403, 429 and 5xx becomes `search_failed` with the HTTP status in the message.
3. **Claim grouping is lexical.** Paraphrases with little word overlap stay as separate claims, and so look less corroborated than they are. That errs towards caution. Semantic grouping using embeddings can follow once Voyage is live.
4. **Publication dates come from page metadata, guessed by trafilatura, or from the search result.** A guessed date can be wrong, and the outdated rule depends on it. The UI shows the date it used.
5. **Authority tiers are a transparent heuristic.** They are a curated domain list plus suffix rules, not a truth score. The reason is always shown. The lists live in `app/domain/research/sources.py` and are easy to extend.
6. **Search cost is a configured estimate** (`SEARCH_COST_PER_CALL_USD`, default $0.008 for one basic search). Set it to your plan's actual price.
7. **Paywalled or login-walled pages are not read.** They are listed as unreadable, by design.
8. **Research is not yet used by drafting.** Phase 6 (orchestrator) will read verified research evidence when generating content.
9. **Pages are read once per run.** Snapshots are kept for the session's lifetime, and a rerun fetches again.

## 5. Configuration added

| Variable | Default | Meaning |
|---|---|---|
| `TAVILY_API_KEY` | unset | Required for research (with `ANTHROPIC_API_KEY`) |
| `TAVILY_BASE_URL` | `https://api.tavily.com` | Search API base URL |
| `TAVILY_TIMEOUT_SECONDS` | `20` | Per-call timeout |
| `SEARCH_COST_PER_CALL_USD` | `0.008` | Cost recorded per search call |
| `RESEARCH_MAX_RUNS_PER_MONTH` | `60` | Runs per workspace per calendar month |
| `RESEARCH_MAX_ACTIVE_RUNS` | `2` | Concurrent runs per workspace |
| `RESEARCH_FETCH_CONCURRENCY` | `4` | Parallel page reads and extractions |
| `RESEARCH_MAX_SOURCE_CHARS` | `60000` | Text kept per source for analysis |
| `RESEARCH_MAX_CLAIMS_PER_SOURCE` | `12` | Claims accepted per source |
| `RESEARCH_CONFLICT_TOLERANCE` | `0.2` | Relative difference at which verified values conflict |

New AI task `research_plan` in `config/ai_tasks.yaml` (fast model). `extract_claims` and `research_synthesis` were already configured.

## 6. Files

**Backend, new:** `app/models/research.py`; `migrations/versions/20261215_0005_research.py`; `app/domain/research/{__init__,sources,search,analysis,prompts,brief,service,pipeline}.py`; `app/api/v1/research.py`; `tests/research_support.py`; `tests/unit/test_research_units.py`; `tests/integration/test_research_pipeline.py`; `tests/api/test_research_api.py`.

**Backend, changed:** `app/core/config.py` (research settings), `config/ai_tasks.yaml` (`research_plan`), `app/domain/resources/service.py` (`create_from_snapshot`), `app/main.py`, `app/models/__init__.py`, `app/workers/tasks.py`, `tests/conftest.py`, `.env.example`.

**Frontend, new:** `src/lib/research.ts`, `src/lib/research.test.ts`, `src/app/(app)/research/page.tsx`, `src/app/(app)/research/[id]/page.tsx`.

**Frontend, changed:** `src/components/app-shell.tsx` (Research nav), `openapi.json`, `src/lib/api/schema.d.ts` (regenerated).

**Docs:** this report, `README.md` (status and Research setup), `docs/ROADMAP.md` (Phase 5 implemented).
