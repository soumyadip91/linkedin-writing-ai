# LinkedIn Writing Intelligence Platform

> An AI writing platform that learns how you think, researches what matters, and writes in your voice.

**Project status:** Phase 0 (product and technical planning) complete; awaiting owner approval before Phase 1. No application code exists yet.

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
| [DECISIONS.md](docs/DECISIONS.md) | Decisions that need approval |

## Planned stack

Next.js · React · TypeScript · Tailwind CSS · shadcn/ui · Tiptap — Python · FastAPI · Pydantic · SQLAlchemy · Alembic · Celery — PostgreSQL + pgvector · Redis · S3-compatible storage — Docker.

## Getting started

Setup instructions (clone, install, configure, start infrastructure, migrate, run backend and frontend, run tests) will be added in Phase 1 when the code exists. The planned workflow is described in [docs/DEVELOPMENT.md §2](docs/DEVELOPMENT.md).
