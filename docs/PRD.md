# Product Requirements Document

**Product:** LinkedIn Writing Intelligence Platform (working name)
**Document status:** Phase 0 draft, awaiting owner approval
**Version:** 0.1 (2026-12-15)
**Blueprint sections covered:** 1 (PRD), 2 (Feature breakdown), 21 (MVP and future scope). Non-functional requirements are in section 6 of this document.

---

## 1. Summary

An AI writing platform that learns how you think, researches what matters, and writes in your voice.

The platform helps professionals, founders, marketers, and creators produce LinkedIn posts, articles, and long-form professional writing that is publishable with minimal editing. It does this by combining five logically separated intelligence components, coordinated by a code-driven orchestrator:

| Code | Component | What it owns | Scope |
|---|---|---|---|
| PWM | Professional Writing Mastery | Curated, versioned craft knowledge (principles, frameworks, rubrics, authorized examples) | Global, admin-governed |
| PWD | Personal Writing DNA | A persistent, inspectable, versioned model of one user's voice, built from their own samples and feedback | Per user |
| RIN | Resource Intelligence | The user's library of documents, URLs, notes and references, with classification and usage permissions | Per user (per workspace) |
| RI | Research Intelligence | Live, source-traceable research with a claim ledger and verification status | Per research session |
| WC | Writing Critic | Independent rubric-based evaluation and targeted refinement | Stateless service; results stored per draft |

## 2. Problem statement

1. Generic LLM output is recognisable: predictable openings, empty motivational language, unsupported claims, and a voice that belongs to nobody.
2. Users repeat the same style instructions every session because chat tools have no durable, inspectable memory of how they write.
3. Users' best source material (reports, notes, saved articles) is scattered and is not used when they write.
4. Claims and statistics in AI-written content are frequently fabricated or unattributed, which is a reputational risk on a professional network.
5. No feedback loop exists: edits a user makes to drafts are lost, so the tool never gets closer to their voice.

## 3. Target users and jobs-to-be-done

| Persona | Primary job | What "good" means to them |
|---|---|---|
| Founder / executive | Publish credible thought leadership weekly without a ghostwriter | Sounds like them; ideas are sharp; no factual embarrassment |
| Independent consultant / creator | Grow audience with consistent, high-quality posts | Strong hooks, distinct voice, steady cadence |
| B2B marketer | Produce on-brand content for themselves or executives | Brand and audience knowledge applied automatically; sources attached |
| Professional / job seeker | Build a professional brand | Clear, confident, specific writing without hype |
| Agency / ghostwriter (future) | Write in several clients' voices | Separate DNA profiles and resource libraries per client (needs workspaces, deferred) |

## 4. Product principles

1. **Voice over polish.** A draft that sounds like the author beats a draft that sounds "professional".
2. **Evidence or nothing.** Every research-backed factual claim is traceable to a real, stored source. Unverifiable claims are flagged, never invented.
3. **Inspectable memory.** Users can see, correct, version, export, and delete everything the system has learned about them.
4. **Separation by default.** Craft knowledge, personal memory, resources, and research are stored and retrieved separately; data only crosses boundaries by explicit classification.
5. **Honest software.** No fake controls, no simulated AI responses, no claims of guaranteed "human-indistinguishable" output or AI-detector evasion.
6. **Bounded cost.** Every AI call is budgeted, metered, and attributable to a user and a pipeline step.

## 5. Functional requirements

Requirement IDs are stable and referenced by tests and the roadmap. Priority: **M** = MVP, **V1** = first post-MVP release, **L** = later.

### 5.1 Accounts and access (FR-AUTH)

| ID | Requirement | Priority |
|---|---|---|
| FR-AUTH-1 | Register with email and password; verify email before AI features unlock | M |
| FR-AUTH-2 | Log in, log out, refresh session, view current user | M |
| FR-AUTH-3 | Password reset by single-use, time-limited email token | M |
| FR-AUTH-4 | Role-based access: `user`, `admin` (knowledge governance), `support` (read-only diagnostics, no content access) | M |
| FR-AUTH-5 | Every user gets a personal workspace on registration; all owned data is scoped to a workspace | M |
| FR-AUTH-6 | Social login (Google, LinkedIn OpenID Connect) | V1 |
| FR-AUTH-7 | Multi-member workspaces (teams, agencies) with invitations | L |
| FR-AUTH-8 | TOTP two-factor authentication | V1 |

### 5.2 Personal Writing DNA (FR-DNA)

| ID | Requirement | Priority |
|---|---|---|
| FR-DNA-1 | Upload writing samples as files (TXT, MD, DOCX, PDF) or paste text; tag each with content type (post, article, essay, other) and optional topic | M |
| FR-DNA-2 | Mark each sample's authorship: "written by me", "co-written / edited", "AI-assisted". Only the first counts at full weight | M |
| FR-DNA-3 | Detect and exclude quoted passages and referenced authors' text from style analysis | M |
| FR-DNA-4 | Analyze samples into five memory layers (linguistic, structural, stylistic, intellectual, editorial) with per-observation evidence, frequency, and confidence | M |
| FR-DNA-5 | Classify each observation as consistent, occasional, topic-specific, likely error, explicit preference, or uncertain | M |
| FR-DNA-6 | Show profile status: `insufficient` (below minimum evidence), `provisional`, `established` | M |
| FR-DNA-7 | View profile, see the evidence behind each observation, correct or reject observations, add explicit preferences and banned phrases | M |
| FR-DNA-8 | Every analysis creates an immutable profile version; corrections are layered overrides; nothing is silently overwritten | M |
| FR-DNA-9 | Compare two profile versions (field-level diff) | V1 (basic list in M) |
| FR-DNA-10 | "Test my DNA": generate a short sample on a chosen topic and show which profile elements were applied | M |
| FR-DNA-11 | Remove individual samples; trigger reanalysis | M |
| FR-DNA-12 | Export profile (JSON + Markdown) and delete all DNA data | M |
| FR-DNA-13 | Mark final drafts as "representative of my writing" to add them as samples | M |

### 5.3 Resources (FR-RES)

| ID | Requirement | Priority |
|---|---|---|
| FR-RES-1 | Upload documents (PDF, DOCX, TXT, MD) up to a configured size limit | M |
| FR-RES-2 | Import a URL with safe server-side retrieval; record original URL and retrieval date; never bypass paywalls or authentication | M |
| FR-RES-3 | Create manual notes (brand guidelines, audience notes, positioning) | M |
| FR-RES-4 | Per-resource metadata: title, description, author/publisher, publication date, category, tags, notes | M |
| FR-RES-5 | Usage classification (one or more): Professional Writing Knowledge, Personal Writing Sample, Research Reference, Industry Knowledge, Brand Knowledge, Audience Knowledge, Competitor Reference, General Reference | M |
| FR-RES-6 | Usage scope: all projects, selected projects, own collection only; per-system exclusions | M |
| FR-RES-7 | Collections, custom categories, tags | M |
| FR-RES-8 | Processing status visible (pending, running, completed, failed with reason); retry/reprocess | M |
| FR-RES-9 | Keyword, semantic, and hybrid search with filters | M |
| FR-RES-10 | Duplicate detection (content hash, normalized URL) | M |
| FR-RES-11 | Usage history: which drafts used which passages | M |
| FR-RES-12 | Bulk upload, bulk re-tag | V1 |
| FR-RES-13 | Scanned-PDF OCR | V1 |
| FR-RES-14 | Scheduled re-fetch of URLs to detect changes | L |

### 5.4 Professional Writing Mastery (FR-PWM)

| ID | Requirement | Priority |
|---|---|---|
| FR-PWM-1 | Hierarchical domains → skills → knowledge items with the fields in the master prompt (principle, explanation, application, examples, limitations, source, source type, version, validation status) | M |
| FR-PWM-2 | Item kinds kept distinct: principle, framework, example, editorial rule, research finding, rubric criterion | M |
| FR-PWM-3 | Admin CRUD, draft → review → approved → retired workflow, immutable versions | M |
| FR-PWM-4 | Retrieval test console: query + mode → ranked items with scores | M |
| FR-PWM-5 | Ingest licensed / public-domain / owned resources through extraction → proposed knowledge items → human approval | V1 |
| FR-PWM-6 | Quality monitoring: retrieval hit rates, items never retrieved, items correlated with poor critic outcomes | V1 |
| FR-PWM-7 | Individual user feedback never mutates global knowledge directly | M |

### 5.5 Research Studio (FR-RSH)

| ID | Requirement | Priority |
|---|---|---|
| FR-RSH-1 | Run research on a topic with depth (quick / standard / deep) as a background job with progress | M |
| FR-RSH-2 | Discovery through a configurable search provider; source fetching through the same safe fetcher used by Resources | M |
| FR-RSH-3 | Claim extraction: each claim stored with source, verbatim supporting snippet, and location | M |
| FR-RSH-4 | Verification status per claim: supported (multi-source), single-source, conflicting, unverified; source authority tier and recency recorded | M |
| FR-RSH-5 | Research brief: topic, date, key findings, verified facts, statistics, perspectives, content angles, arguments, sources | M |
| FR-RSH-6 | Distinguish fact, interpretation, hypothesis, opinion | M |
| FR-RSH-7 | Save a source from research into Resources (user action) | M |
| FR-RSH-8 | Research history and re-run | M |
| FR-RSH-9 | Academic search providers (Semantic Scholar, arXiv) | V1 |

### 5.6 Writing Studio and generation (FR-GEN)

| ID | Requirement | Priority |
|---|---|---|
| FR-GEN-1 | Input: topic/prompt, mode (10 modes, or "recommend"), content type, audience, tone adjustments, research toggle and depth, resource scope | M |
| FR-GEN-2 | Multi-stage pipeline: intent → ideas → structure → draft → critique → targeted refinement, with visible step progress | M |
| FR-GEN-3 | Optional "angles first": present 2–3 thesis options before drafting | M |
| FR-GEN-4 | Indicators: which DNA version, resources, knowledge items, and research claims informed the draft | M |
| FR-GEN-5 | Rich-text editor with version history; every AI or user change creates a version | M |
| FR-GEN-6 | Inline citations for research-backed claims, toggleable in export | M |
| FR-GEN-7 | Section-level regeneration and "refine this paragraph" | M |
| FR-GEN-8 | Copy as LinkedIn-ready plain text (Unicode formatting optional), Markdown, DOCX export | M (copy, MD), V1 (DOCX) |
| FR-GEN-9 | Content series / campaigns | L |
| FR-GEN-10 | Direct posting to LinkedIn via official API | L (see decision D-15) |

### 5.7 Writing Critic (FR-WC)

| ID | Requirement | Priority |
|---|---|---|
| FR-WC-1 | Independent evaluation with mode-specific rubric; categorical verdicts per criterion with evidence spans | M |
| FR-WC-2 | Deterministic detectors: cliché/AI-phrase lexicon, banned phrases from DNA, repetition, formatting density, readability, stylometric distance from DNA | M |
| FR-WC-3 | Claim check: every factual claim in the draft is matched to the claim ledger or flagged | M |
| FR-WC-4 | Targeted refinement of failing spans only, with a change budget that protects passing sections; configurable max cycles (default 1, max 3) | M |
| FR-WC-5 | Evaluate user-written text (paste) without generation | M |

### 5.8 Learning (FR-LRN)

| ID | Requirement | Priority |
|---|---|---|
| FR-LRN-1 | Capture feedback events: thumbs, accepted/rejected suggestions, user edits (diff), explicit preference statements | M |
| FR-LRN-2 | Propose profile updates from accumulated events; user approves before a new profile version is created | M |
| FR-LRN-3 | AI drafts never become samples unless the user marks them representative | M |
| FR-LRN-4 | Private content is never used for shared training without explicit opt-in (default off) | M |

### 5.9 Library, dashboard, settings (FR-APP)

| ID | Requirement | Priority |
|---|---|---|
| FR-APP-1 | Content Library: projects, drafts, versions, research briefs; search, filter, delete | M |
| FR-APP-2 | Dashboard: recent work, DNA status, resource overview, usage against quota, quick generate | M |
| FR-APP-3 | Settings: profile, password, default mode/audience, AI data preferences, export all data, delete account | M |
| FR-APP-4 | Usage quotas per plan, enforced server-side | M |
| FR-APP-5 | Billing and subscriptions | V1 |
| FR-APP-6 | Onboarding: upload samples → first DNA → first draft in under 10 minutes | M |

## 6. Non-functional requirements

Targets are measurable and verified in Phase 9 by load tests and synthetic monitoring. They are starting targets, revisited after real usage data exists.

| ID | Area | Target |
|---|---|---|
| NFR-1 | CRUD API latency | p95 < 300 ms, p99 < 800 ms at 50 req/s on the reference deployment |
| NFR-2 | Hybrid search latency | p95 < 800 ms for a workspace with 100k segments (excluding optional rerank); < 1.5 s with rerank |
| NFR-3 | Generation time | LinkedIn post without research: p50 < 45 s, p95 < 120 s end to end; first progress event < 2 s; streaming draft text begins < 20 s |
| NFR-4 | Research time | Standard depth: p50 < 90 s, p95 < 180 s |
| NFR-5 | Ingestion | 20-page PDF searchable p95 < 60 s after upload |
| NFR-6 | Availability | 99.5% monthly for MVP (≈3.6 h downtime), 99.9% target for V1 |
| NFR-7 | Durability | RPO ≤ 15 min (point-in-time recovery), RTO ≤ 4 h; quarterly restore drill |
| NFR-8 | Security | OWASP ASVS 4.0 Level 2 as the verification baseline; zero cross-tenant reads in isolation test suite |
| NFR-9 | Privacy | Export within minutes; account deletion purges primary data within 24 h and backups within the backup retention window (35 days), disclosed in policy |
| NFR-10 | Accessibility | WCAG 2.2 AA for all primary flows |
| NFR-11 | Browser support | Last 2 versions of Chrome, Edge, Firefox, Safari (desktop and iOS/Android); responsive from 360 px |
| NFR-12 | Cost control | Per-request AI cost ceiling enforced; per-user monthly quota; cost per generation tracked to ±5% of provider invoices |
| NFR-13 | Observability | 100% of requests carry a request ID; every AI call logged with model, tokens, latency, cost, step; no content or secrets in logs |
| NFR-14 | Maintainability | Backend test coverage ≥ 80% on services and intelligence modules; type-checked (mypy strict on new code; TypeScript strict) |

## 7. Product feature breakdown (by navigation area)

| Area | MVP capabilities | Deferred |
|---|---|---|
| Dashboard | Recent projects/drafts, DNA status card, resource counts and failures, research activity, quota usage, quick generate | Analytics on published-post performance |
| AI Writing Studio | Prompt, mode, content type, audience, tone, research toggle/depth, resource scope, angles-first, pipeline progress, editor, critic panel, refine, versions, copy/export, "what informed this draft" panel | Collaborative editing, series planner, scheduler |
| My Writing DNA | Samples, five layer views with evidence, status, corrections, preferences, banned phrases, versions list, reanalyze, test, export, delete | Visual version diff, multiple personas per user |
| Resources | Overview, documents, websites, research references, writing references, collections, categories, tags, search (keyword/semantic/hybrid), detail view with extracted text and segments, status, usage history, edit, delete, reprocess | OCR, bulk ops, scheduled re-fetch, browser clipper |
| Research Studio | Topic, depth, progress, brief, sources, claim ledger with status, save source to Resources, history | Academic providers, monitoring/alerts on topics |
| Writing Skill Manager (admin) | Domains, skills, knowledge items, versions, approval workflow, retrieval tests, writing modes and rubrics config | Ingestion-assisted extraction, quality dashboards |
| My Content Library | Projects, drafts, versions, briefs, search, filter, delete | Tags/folders for content, bulk export |
| Settings | Account, security, defaults, AI data preferences, export, delete account, usage | Billing, team management, API keys |

## 8. Success metrics

**Primary (north star):** share of generated drafts the author rates "publishable with minimal edits", measured by (a) explicit rating and (b) normalized edit distance between final AI version and what the user copies/exports.

| Metric | Definition | MVP target (first 50 active users) |
|---|---|---|
| Publishable rate | Drafts rated 4–5 of 5 on "ready to publish" | ≥ 50% |
| Edit effort | Median normalized character edit distance, AI final → exported | ≤ 25% |
| Voice match | Author's blind pick between platform draft and generic-LLM draft on the same brief | Platform chosen ≥ 70% |
| Factual integrity | Research-backed claims in exported drafts with a valid source | 100% (hard requirement); spot-check audit monthly |
| Activation | New users who upload ≥ 5 samples and generate ≥ 1 draft within 24 h | ≥ 40% |
| Retention | Week-4 retention of activated users | ≥ 30% |
| Unit economics | AI cost per active user per month | ≤ 35% of plan price |

## 9. MVP scope and future release scope (Blueprint §21)

### 9.1 MVP definition

The MVP is the smallest product that demonstrates all eight acceptance workflows (A–H) end to end, with real persistence, real AI calls, and security enforced. It is narrow in breadth, not in integrity.

**In MVP**

- Auth (email/password, verification, reset), personal workspace, RBAC with `user` and `admin`.
- Resources: upload (PDF, DOCX, TXT, MD), URL import (SSRF-safe), notes, classification and scope, collections, categories, tags, hybrid search, status, usage history.
- Writing DNA: samples, quote exclusion, stylometry + LLM analysis, five layers with evidence, status thresholds, corrections, versions, test, export, delete, "mark as representative".
- PWM: seeded knowledge base (curated by us and approved by the owner, see decision D-12), admin CRUD and approval workflow, retrieval test console, 10 writing modes with rubrics.
- Research: one search provider behind the abstraction, safe fetcher, claim ledger, verification statuses, brief, history.
- Orchestrator + generation: full pipeline for LinkedIn posts and articles, angles-first option, streaming draft, provenance panel.
- Critic: rubric evaluation, deterministic detectors, claim check, one refinement cycle by default.
- Learning: feedback capture, proposed profile updates requiring approval.
- Library, dashboard, settings, quotas, data export, account deletion.
- Docker dev environment, CI, staging and production deployment, backups, monitoring.

**Explicitly not in MVP**

| Deferred item | Release | Reason |
|---|---|---|
| Billing (Stripe) and plan self-service | V1 | Quotas suffice for a closed beta |
| Social login, 2FA | V1 | Email/password with strong hygiene is adequate for beta |
| PWM ingestion-assisted extraction from long documents | V1 | Seed corpus is hand-curated; extraction needs a mature review UI |
| OCR for scanned PDFs | V1 | Adds heavy dependency; detect and report "no text layer" instead |
| DOCX export, version visual diff | V1 | Copy + Markdown cover beta needs |
| Academic search providers | V1 | One general provider proves the pipeline |
| Teams / agencies (multi-member workspaces, multiple personas) | Later | Schema is workspace-ready now; UI and billing later |
| LinkedIn API publishing and post analytics | Later | Requires LinkedIn partner approval; ToS constraints |
| Scheduling, series planning, browser extension | Later | Not needed to validate the core value |
| Languages other than English | Later | Stylometric baselines and rubrics are English-first |
| Fine-tuned or custom models | Later | Retrieval + profiles first; only with opt-in data and evidence it helps |

### 9.2 Release sequence

1. **MVP (closed beta, 20–50 users):** acceptance workflows A–H, quotas, manual onboarding support.
2. **V1 (paid launch):** billing, social login, 2FA, DOCX export, OCR, PWM ingestion assistance, version diff, academic sources.
3. **V2:** teams and agencies, multiple personas, content calendar, LinkedIn integration (subject to API access), performance analytics feeding the learning loop.

## 10. Assumptions and constraints

- English-language content in MVP.
- Users supply their own original samples; the platform cannot verify authorship and relies on the user's declaration.
- No scraping of LinkedIn. Users paste or upload their own posts (LinkedIn's data export is the recommended route).
- AI providers process user content under their API terms; this is disclosed in the privacy policy. Provider choice and data-retention settings are decision D-02.
- Commercial launch requires Terms of Service, Privacy Policy, and a DPA reviewed by counsel; this is outside engineering scope but on the risk register.
