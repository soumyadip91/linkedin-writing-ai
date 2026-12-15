# Architectural Decisions Requiring Owner Approval

**Status:** Awaiting approval. Phase 1 starts only after these are approved or amended.
**How to respond:** approve all recommendations, or list the decision IDs you want changed (e.g. "D-02: use Sonnet as writer; D-08: AWS from day one"). Approved decisions become ADRs in `docs/adr/`.

---

| ID | Decision | Recommendation | Main alternatives | Why it matters (cost / risk / reversibility) |
|---|---|---|---|---|
| **D-01** | Where the code lives | Create a **private GitHub repository** (e.g. `linkedin-writing-ai` under your account) and commit this blueprint as the first commit; all later phases work through branches and PRs | Keep files only in the project folder; use your own existing repo | Needed for CI, history, and PR review. Easily reversible. Requires your go-ahead because it creates something in your GitHub account |
| **D-02** | AI model allocation and provider | **Anthropic as primary**: writer = Claude Opus 5.5, critic = Claude Sonnet 5.5, utility = Claude Haiku 5.5. All configurable per task; provider abstraction supports adding OpenAI or others as fallback | Sonnet 5.5 as writer (~35% cheaper per post, quality to be measured); multi-vendor from day one | Largest cost driver (COSTS.md §3). Reversible by config. Also determines the data-processing terms disclosed to users |
| **D-03** | Embedding and rerank model | **Voyage `voyage-4` at 1024 dimensions** + `rerank-3`; `vector(1024)` columns | OpenAI `text-embedding-3-small` (1536-d, $0.02/M); `voyage-4-lite` | Fixes vector column dimensions; changing later needs a re-embedding migration (supported by design, but costs a background job) |
| **D-04** | Tenancy model and isolation | **Workspace-scoped from day one** (one personal workspace per user in MVP) + **PostgreSQL RLS** as defense in depth | User-scoped only (simpler now, expensive to retrofit teams); app-layer checks only | Hard to change later; directly mitigates the most severe risk (cross-tenant leak) |
| **D-05** | Authentication approach | **Built in-house in FastAPI**: Argon2id, short-lived JWT access cookie + rotating opaque refresh token with reuse detection, httpOnly cookies, CSRF double-submit; social login and 2FA in V1 | Managed auth (Clerk, Auth0, Supabase Auth) | The spec defines our own auth endpoints. Managed auth reduces security work but adds a vendor and per-MAU cost. Moderately reversible |
| **D-06** | Background processing | **Celery 5 + Redis broker**, PostgreSQL as source of truth for job state (outbox + sweeper) | Dramatiq, arq, Temporal | Affects reliability design; Temporal is stronger but heavier to run. Reversible with effort |
| **D-07** | Research search provider | **Tavily** as primary (LLM-oriented, returns content, ~$0.008/search), behind the `SearchProvider` interface; our own SSRF-safe fetcher stores the source text used for quote verification | Brave ($5/1k), Exa, Anthropic web search tool ($10/1k + tokens) | Low cost impact (≈ $0.05 per standard research run); easily swappable |
| **D-08** | Hosting and region | **Managed PaaS (Render reference design) in a single US region** for MVP, Cloudflare R2 or S3 for objects, containerized for a later move to AWS | AWS ECS/RDS from day one; EU region | Affects ops effort and data-residency promises. If you plan to market to EU users early, choose an EU region now |
| **D-09** | Frontend building blocks | **shadcn/ui (Radix) + Tiptap editor + TanStack Query + generated OpenAPI client** | MUI or Mantine; Lexical editor | Shapes the whole UI codebase; changing the editor later is costly |
| **D-10** | Backend style | **Modular monolith** (one codebase; API, worker, fetcher process types) with enforced package boundaries | Microservices | Microservices would add months of overhead with no benefit at this scale |
| **D-11** | Real-time progress | **Server-Sent Events** for job progress and draft streaming, polling fallback | WebSockets | SSE is simpler and sufficient (server → client only) |
| **D-12** | Global professional knowledge source | **Original, hand-authored seed corpus** (≈150–300 items across 10 domains + 10 modes and rubrics) written by us and reviewed by you; every future source requires a rights record; **no ingestion of copyrighted books** | Licensing third-party content; extraction from public-domain classics | Legal exposure and product quality. Needs 40–80 hours of your review time in parallel with Phase 4 |
| **D-13** | Meaning of `/documents` vs `/resources` | `/documents` = **Writing DNA sample files**; `/resources` = knowledge library. One shared upload/storage service underneath | Merge into `/resources` with a classification | Removes ambiguity in the spec without two upload systems |
| **D-14** | Usage limits and pricing guardrails | **Hard monthly quotas from MVP** (beta: 40 generations, 15 research runs per user); billing (Stripe) in V1; target plan price $39–49/month on the recommended model mix | Unlimited beta; billing in MVP | Caps beta AI spend at ≈ $25–30 per user worst case |
| **D-15** | LinkedIn integration | **None in MVP**: copy/export only; no scraping; official LinkedIn APIs considered only later | Build posting integration | LinkedIn API access requires approval; ToS risk |
| **D-16** | MVP boundary | Approve the **MVP scope in PRD §9** (and its deferred list) as the contract for Phases 1–9 | Expand or reduce scope | Primary control against the highest-scored risk (scope creep) |

## Points where your product judgement is specifically needed

1. **Target customer for the beta:** founders/executives, creators, or marketers? This changes which writing modes and seed knowledge we polish first.
2. **Design partners:** can you recruit 10–20 people willing to share 10+ of their own posts and rate drafts? Writing quality cannot be validated without them.
3. **Data residency:** are early users mainly in the US, EU, or India? (Affects D-08.)
4. **Product name and domain:** needed by Phase 8 for email sender, cookies, and branding.
