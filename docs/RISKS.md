# Technical Risk Register

**Status:** Phase 0 draft, awaiting approval
**Blueprint section covered:** 20 (Main technical risks and mitigation strategies)
**Scale:** Likelihood (L) and Impact (I) from 1 (low) to 5 (high); Score = L × I. Reviewed at every phase gate.

---

| ID | Risk | L | I | Score | Mitigation | Early warning signal | Phase |
|---|---|---|---|---|---|---|---|
| R-01 | **Output quality does not clearly beat a generic LLM**, so users see no reason to pay | 3 | 5 | 15 | Blind comparison evals from Phase 6; angles-first flow to improve ideas; DNA exemplars; critic loop; recruit 10–20 design-partner users early; quality bar defined before building UI polish | Blind preference < 60% for platform drafts | 3, 6, 7 |
| R-02 | **AI cost per user exceeds willingness to pay** | 3 | 4 | 12 | Per-step metering from day one; quotas; caching; model-mix evals (Sonnet drafting); batch API for offline work; context budgets | Typical-user cost > $20/month in beta | 6, 9 |
| R-03 | **Fabricated or misattributed facts reach a user's published post** | 3 | 5 | 15 | Claim ledger with code-verified quotes; critic claim check blocking unsupported numbers; URLs only from stored sources; UI marks unverified claims; post-launch audit sampling | Any unsupported numeric claim in final drafts in eval set | 5, 7 |
| R-04 | **Cross-tenant data leak** through a missed ownership check or retrieval bug | 2 | 5 | 10 | Scoped repositories, retrieval gateway requiring scope, PostgreSQL RLS, generated tenant-isolation test matrix, code review checklist | Any isolation test failure; RLS coverage check failing | 1–9 |
| R-05 | **Indirect prompt injection** via uploaded documents or web pages alters output or attempts exfiltration | 4 | 3 | 12 | No data-access tools for LLMs; delimiting and labelling; hidden-text stripping; injection detector; output validation; red-team fixtures in CI | Detector hits; critic flags off-brief content | 2, 5, 6 |
| R-06 | **Writing DNA overfits to noise** (topic vocabulary, one-off quirks, quoted authors) or underfits with few samples | 4 | 4 | 16 | Deterministic stylometry with dispersion; observation classification; quote masking; evidence validation; status thresholds; user corrections; held-out fidelity evals | Users reject > 25% of observations | 3 |
| R-07 | **SSRF or malicious file exploit** in ingestion | 2 | 5 | 10 | Dedicated fetcher with IP pinning and per-hop validation, egress proxy, sandboxed parsers with resource limits, file-type verification, optional AV scan | SSRF-block or parser-timeout spikes | 2 |
| R-08 | **Copyright and licensing exposure** from ingesting third-party writing into global knowledge | 3 | 4 | 12 | Rights gate on every knowledge source; original seed corpus; no book ingestion; counsel review before launch | Any source without rights evidence | 4 |
| R-09 | **Provider dependency** (outage, price change, model deprecation, behaviour change) | 3 | 3 | 9 | Provider abstraction, task-based registry, fallback models, eval suite to qualify new models quickly, pinned model IDs | Provider error rate > 2%; deprecation notices | 1, 6 |
| R-10 | **Scope creep / timeline overrun** given the very broad specification | 4 | 4 | 16 | Strict MVP boundary (PRD §9), phase gates with acceptance criteria, defer non-core features, single owner for scope decisions | Phase exceeding estimate by > 30% | All |
| R-11 | **Latency of multi-stage pipeline** feels slow (45–120 s) | 4 | 3 | 12 | Visible step progress, streamed drafting, angles-first, parallel retrieval, smaller models for cheap steps, caching | p95 > 150 s; abandonment before completion | 6, 8 |
| R-12 | **Vector search degradation with filters** (few results under strict permissions) or at scale | 2 | 3 | 6 | pgvector iterative scans, denormalized filter columns, exact search for small workspaces, retrieval golden set, quantization path | Recall drops on golden set; p95 search > 800 ms | 2, 9 |
| R-13 | **Critic is unreliable** (misses defects or nitpicks good drafts, causing over-editing) | 3 | 4 | 12 | Separate model; categorical rubric verdicts with spans; deterministic detectors; diff guard limiting refinement scope; critic eval set with seeded defects | Users revert refined versions frequently | 7 |
| R-14 | **LinkedIn platform constraints** (no official posting API access; ToS on automation) | 4 | 2 | 8 | MVP uses copy/export only; no scraping; LinkedIn integration only via official programmes later | — | Later |
| R-15 | **Privacy and regulatory obligations** (GDPR/CCPA rights, AI transparency rules, processor agreements) | 3 | 4 | 12 | Export and deletion built into MVP; processor list; data residency decision; counsel review; no training on user data without opt-in | Launch in EU without review | 9 |
| R-16 | **Background job loss or silent failure** | 2 | 4 | 8 | PostgreSQL job truth, outbox sweeper, acks_late, heartbeats, dead-letter view, alerts | Jobs stuck in running > timeout | 1, 2 |
| R-17 | **Single-developer bus factor** and AI-generated code quality drift | 3 | 4 | 12 | Strong typing, tests as specification, ADRs, phase reports, code review checklist, import-linter boundaries | Rising defect rate per phase | All |
| R-18 | **Text extraction quality** (complex PDFs, tables, scanned docs, JS-heavy pages) | 4 | 2 | 8 | Parser fallbacks, clear failure codes, OCR in V1, search provider content as fallback for JS pages, user can paste text | Extraction failure rate > 10% | 2 |
| R-19 | **Abuse** (spam generation, credential stuffing, cost attacks via free accounts) | 3 | 3 | 9 | Email verification before AI, quotas, rate limits, CAPTCHA on sign-up if abused, closed beta invitations | Sign-up spikes; cost anomalies | 1, 9 |
| R-20 | **Users expect "undetectable AI" claims** | 3 | 2 | 6 | Positioning on voice and quality; explicit statement that no detector-evasion is promised; no artificial error injection | Support requests about detectors | 8 |

## Top risks (score ≥ 15) and owner actions

1. **R-06 DNA fidelity (16)** and **R-01 quality (15):** build the evaluation harness and design-partner group before Phase 3 ends; treat writing quality as the release gate, not feature count.
2. **R-10 scope (16):** approve the MVP boundary in DECISIONS.md and hold to it.
3. **R-03 factual integrity (15):** the claim ledger and blocking claim check are MVP requirements, not enhancements.
