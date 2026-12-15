# Phase 0 Blueprint: Index

**Status:** Complete draft, awaiting owner approval (see [DECISIONS.md](DECISIONS.md))
**Date:** 2026-12-15

This index maps the 22 required blueprint sections to the documents that contain them.

| # | Blueprint section | Document |
|---|---|---|
| 1 | Product Requirements Document | [PRD.md](PRD.md) §1–6, §8, §10 |
| 2 | Product feature breakdown | [PRD.md](PRD.md) §5 (functional requirements) and §7 (by navigation area) |
| 3 | System architecture | [ARCHITECTURE.md](ARCHITECTURE.md) §1–6, §9 |
| 4 | Five-component intelligence architecture | [INTELLIGENCE.md](INTELLIGENCE.md) §1–3 |
| 5 | Resource Intelligence design | [INTELLIGENCE.md](INTELLIGENCE.md) §3–4 |
| 6 | Writing DNA processing pipeline | [INTELLIGENCE.md](INTELLIGENCE.md) §5 |
| 7 | Professional knowledge ingestion pipeline | [INTELLIGENCE.md](INTELLIGENCE.md) §6 |
| 8 | Research and verification pipeline | [INTELLIGENCE.md](INTELLIGENCE.md) §7 |
| 9 | Orchestration and generation pipeline | [INTELLIGENCE.md](INTELLIGENCE.md) §8 (includes writing modes) |
| 10 | Writing Critic architecture | [INTELLIGENCE.md](INTELLIGENCE.md) §9 (and §10 continuous learning) |
| 11 | Database schema and ER diagram | [DATABASE.md](DATABASE.md) |
| 12 | API architecture | [API.md](API.md) |
| 13 | Frontend architecture | [ARCHITECTURE.md](ARCHITECTURE.md) §8 |
| 14 | Security and privacy model | [SECURITY.md](SECURITY.md) |
| 15 | Background processing architecture | [ARCHITECTURE.md](ARCHITECTURE.md) §7 |
| 16 | Testing strategy | [DEVELOPMENT.md](DEVELOPMENT.md) §3 |
| 17 | Deployment strategy | [DEVELOPMENT.md](DEVELOPMENT.md) §4 |
| 18 | Infrastructure requirements | [DEVELOPMENT.md](DEVELOPMENT.md) §5 |
| 19 | Estimated operational costs and assumptions | [COSTS.md](COSTS.md) |
| 20 | Main technical risks and mitigations | [RISKS.md](RISKS.md) |
| 21 | MVP scope and future release scope | [PRD.md](PRD.md) §9 |
| 22 | Development roadmap with dependencies | [ROADMAP.md](ROADMAP.md) |
| — | Decisions requiring approval | [DECISIONS.md](DECISIONS.md) |

## Key conclusions

1. **Architecture:** a modular monolith (FastAPI API + Celery workers + isolated fetcher) on PostgreSQL/pgvector, Redis, and S3-compatible storage, with a Next.js frontend. The orchestrator is a deterministic, persisted workflow; LLMs never get data-access tools. This is the core of both the security model and cost control.
2. **Separation of the five systems** is enforced physically (separate tables and embedding tables per corpus), logically (one retrieval gateway that requires a scope), and in the database (row-level security).
3. **Quality strategy:** deterministic stylometry plus evidence-validated LLM analysis for Writing DNA; a code-verified claim ledger for research; an independent critic using a different model with categorical rubric verdicts and span-targeted refinement.
4. **Realistic effort:** about 22–31 weeks for the MVP with one experienced engineer using AI assistance; 32–42 weeks for the full specification.
5. **Realistic cost:** about $0.25–0.50 per LinkedIn post with the recommended model mix, ≈ $17.50 AI cost for a typical active user per month, and $250–500/month infrastructure for the MVP. AI usage is 85–95% of variable cost.
