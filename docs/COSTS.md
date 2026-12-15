# Operational Cost Model and Assumptions

**Status:** Phase 0 draft, awaiting approval
**Blueprint section covered:** 19 (Estimated operational costs and assumptions)
**Prices checked:** 15 December 2026. Provider prices change often; the application reads prices from a versioned price table (`config/pricing.yaml`) and this document should be re-checked before launch.

---

## 1. Price inputs

### 1.1 Language models (USD per million tokens)

| Model (role in this design) | Input | Output | Cache read | Batch (50% off) | Source |
|---|---|---|---|---|---|
| Claude Opus 5.5 (writer: ideas, draft, refine, DNA synthesis) | 4.00 | 20.00 | 0.20 | 2.00 / 10.00 | Anthropic pricing page |
| Claude Sonnet 5.5 (critic, research synthesis) | 2.00 | 10.00 | 0.10 | 1.00 / 5.00 | Anthropic pricing page |
| Claude Haiku 5.5 (classification, extraction, per-sample analysis), prompts ≤ 100k tokens | 0.10 | 0.50 | 0.01 | 0.05 / 0.25 | Anthropic pricing page |
| Reference only: OpenAI GPT-5 mini | 0.25 | 2.00 | — | — | Third-party price tracker |

Prompt-cache writes cost 1.25× input (5-minute TTL) or 2× input (1-hour TTL). Thinking tokens on reasoning models are billed as output tokens, which is why output estimates below are larger than the visible text.

### 1.2 Embeddings and rerank (USD per million tokens)

| Model | Price | Dimensions | Free allowance | Source |
|---|---|---|---|---|
| Voyage `voyage-4` (recommended) | 0.06 | 1024 default (256/512/2048 supported), 32k context | 200M tokens | Voyage AI pricing and model docs |
| Voyage `voyage-4-lite` | 0.02 | 1024 | 200M tokens | Voyage AI |
| Voyage `voyage-4-large` | 0.12 | 1024 | 200M tokens | Voyage AI |
| Voyage `rerank-3` | 0.05 | — | 200M tokens | Voyage AI |
| OpenAI `text-embedding-3-small` (alternative) | 0.02 (batch 0.01) | 1536 | — | Third-party, checked Nov 2026 |
| OpenAI `text-embedding-3-large` (alternative) | 0.13 | 3072 | — | Third-party, checked Nov 2026 |

### 1.3 Search providers (USD per 1,000 searches)

| Provider | Price | Notes |
|---|---|---|
| Tavily (recommended for MVP) | 8 (basic), 16 (advanced) | Built for LLM agents; returns cleaned content; free 1,000 credits/month |
| Brave Search API | 5 | Independent index; we fetch pages ourselves |
| Exa | 4 (lite) to 15 (deep reasoning); contents +1 per 1,000 pages | Neural search, good for "find similar" |
| Serper | 0.30–1.00 | Google SERP data only; no content |
| Anthropic web search tool | 10, plus tokens for results | Convenient but couples search to the LLM call and reduces our control over source storage and verification |

Sources: Anthropic pricing (platform.claude.com/docs/en/about-claude/pricing), Voyage AI pricing (docs.voyageai.com/docs/pricing), Voyage model docs (mongodb.com/docs/voyageai/models), OpenAI embeddings price check (activepieces.com, Nov 2026), search API comparison (resources.rework.com, Dec 2026).

## 2. Unit costs per operation

Token assumptions are estimates for the pipeline designed in INTELLIGENCE.md and will be replaced by measured values from `ai_usage` during Phase 6–7.

### 2.1 LinkedIn post, no research (recommended model mix)

| Step | Model | Input tok | Output tok (incl. thinking) | Cost |
|---|---|---|---|---|
| Intent + mode | Haiku 5.5 | 3,000 | 800 | $0.001 |
| Ideas + structure | Opus 5.5 | 10,000 | 4,000 | $0.120 |
| Draft (streamed) | Opus 5.5 | 16,000 | 3,000 | $0.124 |
| Claim check | Haiku 5.5 | 3,000 | 500 | $0.001 |
| Critique | Sonnet 5.5 | 10,000 | 3,000 | $0.050 |
| Refinement (≈60% of runs) | Opus 5.5 | 14,000 | 2,000 | $0.058 (expected) |
| Re-evaluation (≈60% of runs) | Sonnet 5.5 | 8,000 | 1,500 | $0.019 (expected) |
| Query embeddings + rerank | Voyage | ~16,000 | — | $0.001 |
| **Total** | | | | **≈ $0.37** |
| With prompt caching of shared prefixes (~10–15% saving) | | | | **≈ $0.32–0.34** |

**Range:** $0.25–0.50 depending on context size, thinking length, and refinement cycles.

### 2.2 Other operations

| Operation | Main cost drivers | Estimated cost |
|---|---|---|
| Research, quick (3 queries, ~5 sources) | Search $0.024, extraction (Haiku), synthesis (Sonnet) | $0.08–0.12 |
| Research, standard (6 queries, ~10 sources) | Search $0.048, claim extraction on ~40k tokens (Haiku ≈ $0.01), verification + brief (Sonnet ≈ $0.13) | $0.17–0.25 |
| Research, deep (12 queries, ~25 sources) | As above × 2.5 | $0.40–0.65 |
| Article (1,200–2,000 words), no research | Larger context and output, 1–2 refinement cycles | $0.60–0.90 |
| Writing DNA analysis (20 samples, ~16k words) | Per-sample Haiku passes ($0.015), Opus synthesis ($0.30) | $0.30–0.40 |
| DNA test generation | Short draft without critique loop | $0.10–0.15 |
| Standalone evaluation of pasted text | Sonnet critique + Haiku claim check | $0.05–0.07 |
| Resource ingestion (50-page PDF, ~35k tokens) | Embeddings $0.002 + Haiku classification $0.001 | ≈ $0.003 |
| URL import | Fetch + embeddings + classification | ≈ $0.001 |

Embedding costs are negligible at MVP scale and fall within Voyage's 200M-token free allowance (about 5,700 fifty-page PDFs).

### 2.3 Model-mix alternatives for the writer role

| Writer model | Post (no research) | Article | Trade-off |
|---|---|---|---|
| Opus 5.5 (recommended for beta) | ≈ $0.33 | ≈ $0.75 | Best reasoning and idea quality; quality is the product's differentiator |
| Sonnet 5.5 | ≈ $0.22 | ≈ $0.50 | ~35% cheaper per post; quality difference to be measured with blind evals in Phase 6 |
| Opus for ideas, Sonnet for drafting | ≈ $0.27 | ≈ $0.62 | Middle ground; likely the long-term default if evals show parity in drafting |

## 3. Per-user monthly AI cost

| Profile | Monthly activity | Opus writer | Sonnet writer |
|---|---|---|---|
| Light | 8 posts (2 with research), 1 DNA analysis, 10 resources | ≈ $3.50 | ≈ $2.50 |
| Typical | 30 posts (10 with standard research), 3 articles (deep research), 2 DNA analyses, 5 DNA tests, 10 evaluations, 40 resources | ≈ $17.50 | ≈ $12.50 |
| Heavy | 100 posts (40 with research), 12 articles, 4 DNA analyses | ≈ $57 | ≈ $40 |

**Implication for pricing (decision D-14):** with a target of AI cost ≤ 35% of plan price, a typical user needs a plan around **$39–49/month** on the Opus mix or **$29–39** on the Sonnet mix. Hard monthly quotas (generations, research runs) are required from day one to cap heavy-user losses; a beta quota of 40 generations and 15 research runs per user per month bounds worst-case beta AI spend at roughly **$25–30 per user**.

## 4. Infrastructure monthly cost

| Item | Local dev | Staging | MVP production (≤ 500 users) | Growth (≈ 5,000 users) |
|---|---|---|---|---|
| Frontend hosting | $0 | $7–20 | $20–25 | $50–150 |
| API instances | $0 | $7–25 | $50–100 (2 instances) | $200–500 |
| Workers + fetcher | $0 | $7–25 | $60–125 | $300–900 |
| PostgreSQL + pgvector (managed, PITR) | $0 | $15–25 | $60–120 (2 vCPU / 4–8 GB) | $300–800 (larger instance + replica) |
| Redis (managed) | $0 | $0–10 | $10–30 | $50–150 |
| Object storage + backups | $0 | $1–5 | $5–20 | $30–100 |
| Email (transactional) | $0 | $0 | $15–20 | $50–100 |
| Error tracking + observability | $0 | shared | $26–75 | $100–400 |
| DNS / CDN / WAF | $0 | shared | $0–25 | $25–250 |
| **Total infrastructure** | **$0** | **$40–135** | **≈ $250–500** | **≈ $1,100–3,350** |

Managed PostgreSQL reference points (April 2026 checks): DigitalOcean 2 vCPU / 4 GB / 60 GB ≈ $61/month; Supabase Pro with Medium compute ≈ $75/month; AWS RDS db.m5.large single-AZ ≈ $155/month.

## 5. Total cost of ownership snapshot

| Stage | Users (MAU) | AI cost / month | Infra / month | Total |
|---|---|---|---|---|
| Closed beta | 30 | $300–550 (quota-capped) | $290–635 (prod + staging) | **≈ $600–1,200** |
| Early paid | 300 | $3,000–5,500 | $400–700 | **≈ $3,400–6,200** |
| Growth | 2,000 | $20,000–35,000 | $1,100–3,350 | **≈ $21,000–38,000** |

AI usage is 85–95% of variable cost at every stage after beta. The highest-leverage cost controls are, in order: prompt caching of stable prefixes, right-sizing context budgets, routing classification/extraction to the small model, capping refinement cycles, measuring whether Sonnet drafting matches Opus quality, and using the Batch API (50% off) for non-interactive work such as DNA reanalysis and PWM publishing.

## 6. One-time and non-engineering costs (not included above)

- Legal: Terms of Service, Privacy Policy, DPA, AI-content disclosures (counsel review before paid launch).
- Penetration test before paid launch (typically a few thousand USD for a scoped web app test; obtain quotes).
- Seed knowledge authoring and review time (owner + writer), estimated 40–80 hours for the MVP corpus.
- Human evaluation panels for quality validation (paid raters or beta incentives).

## 7. Assumptions to validate

1. Token counts per step (measure in Phase 6; replace estimates).
2. Share of runs needing refinement (assumed 60%).
3. Share of posts using research (assumed one third).
4. Typical user activity profile (measure in beta).
5. Prompt-cache hit rate (target > 60% of eligible prefix tokens).
6. Provider prices unchanged through launch.
