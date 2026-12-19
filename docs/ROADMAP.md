# Development Roadmap

**Status:** Phase 0 approved; Phases 1 to 8 implemented and merged; Phase 9 implemented (pull request open for review); deployment to hosted staging and production awaits the hosting accounts ([launch checklist](LAUNCH_CHECKLIST.md))
**Blueprint section covered:** 22 (Development roadmap with dependencies)

---

## 1. Effort assumptions (read first)

- Estimates assume **one experienced full-stack engineer working full time with AI-assisted development** (Claude Code), with the owner available for reviews and decisions within one working day.
- "Weeks" are calendar weeks of focused work, including tests, documentation, and fixing what testing finds. They exclude waiting for approvals, legal work, and recruiting beta users.
- AI assistance compresses coding, not validation. The slowest parts of this product are evaluating writing quality with real people, tuning the DNA analysis, and hardening ingestion against messy real-world files. These are where estimates are most likely to slip.
- Ranges are honest uncertainty, not padding. Expect the upper bound if requirements change mid-phase.

| Scope | Estimate |
|---|---|
| MVP (Phases 1–9 at MVP depth; sum of the phase table below) | **22–31 weeks (≈ 5–7 months)** |
| Full specification as written (all phases at full depth, V1 features) | **32–42 weeks** |
| With two engineers (parallel frontend/backend from Phase 2) | MVP ≈ 14–19 weeks |
| Fastest credible path to a usable internal alpha (Phases 1, 2, 3, 6, 7 at reduced depth; PWM seeded via SQL; research deferred) | ≈ 12–15 weeks |

## 2. Phase plan

| Phase | Scope (MVP depth) | Depends on | Estimate | Exit criteria |
|---|---|---|---|---|
| **0. Planning** | This blueprint | — | Done (approved 15 Dec 2026) | Owner approves decisions D-01…D-16 |
| **1. Foundation** | Repo, Docker Compose, CI, backend skeleton (config, logging, errors, health), DB + Alembic + RLS framework, auth (register, verify, login, refresh rotation, logout, reset), RBAC, workspaces, jobs framework (Celery, outbox, SSE), provider abstraction + metering skeleton, frontend shell (design tokens, layout, nav, auth pages), generated API client | 0 | 2.5–3.5 wks · Implemented (PR #1) | App starts with one command; auth flows E2E; tenant-isolation and RLS tests pass; CI green; jobs survive worker restart |
| **2. Resources** | Upload, URL import via fetcher (SSRF suite), notes, parsers, cleaning, classification, metadata, segmentation, embeddings, hybrid search, permissions, collections/categories/tags, processing status, usage history scaffold, Resources UI | 1 | 3–4 wks · Implemented ([report](phase-reports/phase-2.md)) | Workflow B (without generation): PDF + URL ingested, classified, searchable; permission filters proven; failure states visible; retrieval golden set baseline recorded |
| **3. Writing DNA** | Samples (upload/paste), authorship, quote masking, stylometry, per-sample + synthesis analysis, evidence validation, classification, versions, overrides, preferences, test, export, delete, DNA UI | 1, 2 (shared ingestion + embeddings) | 3–4 wks · Implemented ([report](phase-reports/phase-3.md)) | Workflow A (without generation-time application): profile persistent, inspectable, correctable, versioned; evidence validity 100%; design-partner feedback on observation accuracy |
| **4. Professional Mastery** | Domains/skills/items/versions schema, admin CRUD + approval workflow, seed corpus import (authored separately), modes + rubrics as data, chunk + embed + publish with regression test, retrieval test console, Skill Manager UI | 1, 2 (retrieval gateway) | 2–3 wks (+ 40–80 h content authoring in parallel) · Implemented ([report](phase-reports/phase-4.md)); seed corpus awaits owner review | Workflow C: correct principles retrieved for golden requests; publish blocked on regression |
| **5. Research** | Search provider adapter, query planning, fetch via fetcher, claim extraction, quote verification, corroboration, statuses, brief, history, save-to-resources, Research Studio UI | 1, 2 (fetcher, extraction) | Implemented (16 Dec 2026, [report](phase-reports/phase-5.md)) | Workflow D (standalone): every claim links to a stored source and verified quote; unverified claims labelled |
| **6. Orchestrator + generation** | Generation runs/steps, intent + mode, context assembly + budgeting, PWM/DNA/RIN/RI retrieval, ideas, structure, streamed drafting, citations, provenance, Writing Studio core UI, cost precheck + quotas | 2, 3, 4, 5 | Implemented (16 Dec 2026, [report](phase-reports/phase-6.md)); blind comparison harness ready, not yet run live | Workflow E: drafts use all four sources without mixing; provenance panel accurate; per-step cost recorded; first blind quality comparison run |
| **7. Critic + refinement + learning** | Detectors, stylometric voice check, claim check, rubric critic, refinement with diff guard, versioning, feedback capture, learning proposals and approvals | 6 | Implemented (17 Dec 2026, [report](phase-reports/phase-7.md)); critic validated on the code layers, model-critic agreement with human reviewers not yet measured live | Workflows F and G: critic eval targets met; refinements improve failing criteria without damaging passing ones; profile changes only via approved learning events |
| **8. Complete web experience** | Dashboard, Library, Settings (export, deletion, usage), onboarding, responsive layouts, empty/error/loading states everywhere, accessibility pass | 1–7 (incrementally; much UI is built inside earlier phases) | 2–3 wks | Every visible control works; WCAG 2.2 AA checks pass; E2E covers workflows A–H |
| **9. Production readiness** | Security hardening + ZAP, performance tests vs NFRs, monitoring + alerts, backups + restore drill, staging/prod deploy, runbooks, docs | 1–8 | 2–3 wks | Workflow H; NFR targets measured; restore drill done; launch checklist signed off |

Phases 3, 4, and 5 can overlap after Phase 2's retrieval gateway is stable; with one engineer the order is 3 → 4 → 5 so that the highest-risk component (DNA) is validated first.

## 3. Dependency graph

```mermaid
flowchart LR
  P0[0 Planning] --> P1[1 Foundation]
  P1 --> P2[2 Resources<br/>ingestion, fetcher,<br/>retrieval gateway]
  P2 --> P3[3 Writing DNA]
  P2 --> P4[4 Professional Mastery]
  P2 --> P5[5 Research]
  P3 --> P6[6 Orchestrator +<br/>generation]
  P4 --> P6
  P5 --> P6
  P6 --> P7[7 Critic, refinement,<br/>learning]
  P7 --> P8[8 Complete web<br/>experience]
  P1 -.incremental UI.-> P8
  P8 --> P9[9 Production<br/>readiness]
  C[Seed knowledge<br/>authoring, owner] -.parallel.-> P4
  D[Design partners<br/>recruited, owner] -.needed by.-> P3
  D -.needed by.-> P6
```

## 4. Indicative timeline (single engineer, MVP depth, start after approval)

```mermaid
gantt
  dateFormat  YYYY-MM-DD
  axisFormat  %b %d
  title MVP timeline (illustrative, mid-range estimates)
  section Build
  Phase 1 Foundation          :p1, 2027-01-04, 21d
  Phase 2 Resources           :p2, after p1, 25d
  Phase 3 Writing DNA         :p3, after p2, 25d
  Phase 4 Professional Mastery:p4, after p3, 18d
  Phase 5 Research            :p5, after p4, 21d
  Phase 6 Orchestrator        :p6, after p5, 25d
  Phase 7 Critic + learning   :p7, after p6, 21d
  Phase 8 Web experience      :p8, after p7, 16d
  Phase 9 Production readiness:p9, after p8, 16d
  section Owner (parallel)
  Seed knowledge authoring    :c1, 2027-02-01, 40d
  Design partner recruitment  :c2, 2027-01-18, 30d
  Legal docs + counsel        :c3, 2027-04-01, 45d
```

Dates are illustrative only and move with the approval date.

## 5. Milestones

| Milestone | After | What the owner can do |
|---|---|---|
| M1 "Skeleton" | Phase 1 | Sign up, log in, see the app shell on staging |
| M2 "Library" | Phase 2 | Upload real documents and URLs and search them |
| M3 "My voice" | Phase 3 | See and correct their own Writing DNA |
| M4 "First real draft" | Phase 6 | Generate posts that use DNA, resources, craft knowledge, research |
| M5 "Editor-grade" | Phase 7 | Critique, refine, give feedback, approve learning |
| M6 "Closed beta" | Phases 8–9 | Invite design partners onto production |
