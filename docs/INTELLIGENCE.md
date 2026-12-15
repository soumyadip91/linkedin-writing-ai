# Intelligence Architecture

**Status:** Phase 0 draft, awaiting approval
**Blueprint sections covered:** 4 (Five-component intelligence architecture), 5 (Resource Intelligence design), 6 (Writing DNA pipeline), 7 (Professional knowledge ingestion), 8 (Research and verification), 9 (Orchestration and generation), 10 (Writing Critic), plus writing modes and continuous learning.

---

## 1. Design stance

1. **Code orchestrates, models reason.** The orchestrator is a deterministic, persisted workflow. LLMs are called for bounded reasoning tasks (classify, ideate, draft, critique) with explicit inputs. LLMs are never given tools that read or write data stores. This makes permission enforcement, cost control, testing, and prompt-injection containment tractable.
2. **Separate corpora, one gateway.** Each component has its own tables and embedding tables. All retrieval goes through `intelligence/retrieval`, which requires a `RetrievalScope` (workspace, corpus, permission filter, purpose) and refuses unscoped queries.
3. **Deterministic where possible, LLM where necessary.** Stylometry, readability, repetition, banned-phrase detection, and claim-to-source matching are computed in code. LLMs handle what code cannot: interpretation, ideation, critique of reasoning.
4. **Evidence attached to every learned or asserted thing.** DNA observations cite samples; research claims cite snippets; critic findings cite spans.
5. **No arbitrary scores.** The critic issues categorical verdicts per rubric criterion with evidence. Numeric metrics are only those computed deterministically (e.g. average sentence length), labelled as measurements, not quality scores.

## 2. Five components and the orchestrator (Blueprint §4)

```mermaid
flowchart TB
  REQ[Writing request] --> ORCH

  subgraph ORCH[Intelligence Orchestrator]
    I[Intent + mode] --> CA[Context assembly<br/>token budget, dedupe, priority]
    CA --> G[Generation stages]
    G --> E[Evaluation + refinement]
  end

  PWM[(PWM<br/>global knowledge<br/>knowledge_chunks)]
  PWD[(PWD<br/>profile versions<br/>writing_examples)]
  RIN[(RIN<br/>resources<br/>resource_segments)]
  RI[(RI<br/>research sessions<br/>claims + sources)]
  WC[[WC<br/>Writing Critic]]

  RG{{Retrieval gateway<br/>scope + permissions}}
  CA --> RG
  RG --> PWM
  RG --> PWD
  RG --> RIN
  RG --> RI
  E --> WC
  WC -->|rubrics| PWM
  WC -->|profile| PWD
  WC -->|claim ledger| RI
```

### 2.1 Separation rules

| Rule | Enforcement |
|---|---|
| A copywriting guide in Resources never changes the user's DNA | DNA analysis reads only `writing_examples` (user-authored samples). A resource classified `personal_writing_sample` is copied into `writing_examples` only by an explicit user action |
| A resource article never becomes a verified research claim | Research claims originate only from research sessions. Resources can be cited as `resource_reference` with their own provenance, shown separately from verified claims |
| A personal sample never becomes global knowledge | PWM tables have no foreign key to workspaces; promotion is impossible through the API; global ingestion is admin-only from admin-registered sources |
| Research findings never become personal beliefs or global knowledge | Research outputs are linked to a session and a draft, not to the profile; DNA intellectual memory derives only from samples |
| User feedback never mutates PWM | Feedback writes `learning_events` scoped to the workspace; PWM changes require admin workflow |
| Every retrieval is permission-checked | Gateway applies workspace filter, classification filter, scope filter (project/collection), and system exclusions in SQL before ranking; RLS backs it up |

## 3. Retrieval gateway (shared by RIN, PWM, PWD)

### 3.1 Hybrid retrieval

```mermaid
flowchart LR
  Q[Query + scope] --> QE[Query embedding<br/>input_type=query]
  Q --> QT[websearch_to_tsquery]
  QE --> V[pgvector HNSW<br/>cosine, top 50<br/>with permission pre-filter]
  QT --> K[Full-text GIN<br/>ts_rank_cd, top 50<br/>with permission pre-filter]
  V --> F[Reciprocal Rank Fusion<br/>k = 60]
  K --> F
  F --> RR[Optional rerank<br/>top 30 → top k]
  RR --> P[Post-processing<br/>freshness, reliability,<br/>diversity via MMR, dedupe]
  P --> OUT[Passages with provenance]
```

- **Pre-filtering:** permission predicates are in the SQL `WHERE` clause. pgvector ≥ 0.8 iterative index scans (`hnsw.iterative_scan = relaxed_order`) prevent filtered HNSW searches from returning too few rows. For small workspaces, the planner may choose exact search, which is fine.
- **Fusion:** Reciprocal Rank Fusion avoids calibrating cosine and BM25-like scores against each other.
- **Rerank:** cross-encoder rerank (e.g. Voyage `rerank-2.5`/`rerank-3`) applied when the candidate set is large or the purpose is generation context; skipped for interactive search unless the user selects "best match".
- **Diversity:** Maximal Marginal Relevance over the top candidates so one long document does not fill the context.
- **Provenance:** every passage carries `corpus`, `source_id`, `segment_id`, `char_start`, `char_end`, `title`, `url`, `published_at`, and retrieval scores. These flow unchanged into the draft's reference records.
- **Relevance floor:** passages below a calibrated threshold are dropped even if that leaves the slot empty. Irrelevant context is worse than none.

### 3.2 Segmentation

- Structure-aware chunking: split on headings and paragraphs first, then sentences, target 350–600 tokens, 10–15% overlap, never split mid-sentence.
- Each segment stores its heading path (e.g. "Report > Findings > Hiring"), page number (PDF), and character offsets into the canonical extracted text.
- Contextual header: a one-line document context (title + heading path) is prepended to the text that gets embedded, not to the stored text, which improves retrieval of short segments.

## 4. Resource Intelligence design (Blueprint §5)

### 4.1 Ingestion pipeline

```mermaid
flowchart LR
  S[Submit<br/>file / URL / note] --> V[Validate<br/>type, size, URL policy,<br/>quota, duplicate]
  V --> X[Extract<br/>parser per type<br/>or fetcher]
  X --> C[Clean + normalize<br/>boilerplate removal,<br/>Unicode NFC, hidden text strip]
  C --> CL[Classify<br/>suggest category, tags,<br/>usage classification]
  CL --> M[Metadata<br/>title, author, publisher,<br/>published date, language]
  M --> SG[Segment]
  SG --> E[Embed<br/>batch, document mode]
  E --> I[Index<br/>HNSW + tsvector]
  I --> R[Available for retrieval]
  X -. failure .-> FL[failed + reason<br/>visible to user]
  E -. failure .-> FL
```

| Stage | Detail |
|---|---|
| Validate | Extension and magic-byte sniffing must agree; max size (default 25 MB, configurable); page cap for PDFs; SHA-256 content hash for duplicate detection; URL normalized (lowercase host, strip tracking params, sort query) for URL duplicate detection |
| Extract | PDF: `pypdf` with `pdfplumber` fallback; detect "no text layer" and fail with a clear message (OCR is V1). DOCX: `python-docx` under zip-bomb guards. TXT/MD: charset detection. HTML: fetched by the fetcher, main content extracted with `trafilatura`, metadata from `<meta>`, OpenGraph, JSON-LD |
| Clean | Remove boilerplate, navigation, cookie banners; strip zero-width and bidi control characters, HTML comments, and visually hidden text (a prompt-injection vector); normalize whitespace |
| Classify | Fast model suggests category, tags, and usage classification with confidence; the user confirms or edits. Default classification for unconfirmed resources is `general_reference` (least privileged) |
| Metadata | Author, publisher, publication date when present; never invented. Missing fields stay null |
| Embed | Batched; embedding model ID and dimension stored per row so re-embedding to a new model is a background migration |
| Status | `pending → extracting → segmenting → embedding → ready`, or `failed` with `error_code` (e.g. `unsupported_type`, `no_text_layer`, `fetch_blocked_by_robots`, `paywalled_or_login`, `too_large`, `ssrf_blocked`, `provider_error`) |

A resource is shown as ready only after its segments are embedded and indexed. Partial failure (e.g. embedding provider down) leaves the resource `failed` with `retryable=true`; text search on already-extracted text may still work and is labelled as such.

### 4.2 Classification and permissions model

- `resource_usage_permissions` stores: allowed intelligence systems (PWM-reference, DNA-reference, research-evidence, generation-context, critic-evidence), scope (`all_projects`, `selected_projects`, `collection_only`), and excluded systems.
- Mapping from classification to default allowed systems:

| Classification | Generation context | Critic evidence | DNA | Research evidence | Notes |
|---|---|---|---|---|---|
| Professional Writing Knowledge | Yes (as craft guidance) | Yes (rubric context) | No | No | Workspace-local craft notes; never promoted to global PWM |
| Personal Writing Sample | Only via DNA example retrieval after user confirms import as sample | No | Yes (after confirmation) | No | Two-step on purpose |
| Research Reference / Industry Knowledge | Yes (as evidence, labelled "from your resources") | Yes | No | Yes | Claims cite the resource, not a live verification |
| Brand / Audience Knowledge | Yes (constraints and audience profile) | Yes | No | No | Feeds `audience_profile` and `editorial_constraints` slots |
| Competitor Reference | Yes (contrast only, never imitation) | Yes | No | Optional | Generation prompt forbids copying phrasing |
| General Reference | Only when explicitly selected | No | No | No | Safe default |

### 4.3 Resource-aware generation

1. Orchestrator derives knowledge requirements from the intent (facts needed, examples needed, brand/audience constraints).
2. Gateway queries `resource_segments` with the scope and permission filters for the current project.
3. Passages above the relevance floor are grouped by resource, diversified, and token-budgeted.
4. Passages are inserted into the prompt as delimited, labelled, untrusted data blocks with source IDs.
5. The draft cites resources with markers that map to `resource_generation_references` rows (draft version, segment, span used, purpose).
6. Resource usage history is derived from these rows and shown on the resource detail page and in the draft's "What informed this" panel.

## 5. Writing DNA processing pipeline (Blueprint §6)

### 5.1 Pipeline

```mermaid
flowchart TB
  U[Samples uploaded/pasted] --> AU[Authorship declaration<br/>me / co-written / AI-assisted]
  AU --> EX[Extract + clean]
  EX --> QD[Quote and reference detection<br/>blockquotes, quotation spans,<br/>attributions, reposted text]
  QD --> SEG[Segment + embed<br/>writing_examples, document_segments]
  QD --> STY[Deterministic stylometry<br/>per sample]
  QD --> LLM1[Per-sample LLM analysis<br/>fast model, structured output]
  STY --> AGG[Cross-sample aggregation<br/>frequency, variance, topic split]
  LLM1 --> AGG
  AGG --> SYN[Profile synthesis<br/>writer model, structured output,<br/>evidence required per observation]
  SYN --> CLS[Observation classification<br/>consistent / occasional / topic-specific /<br/>likely error / explicit / uncertain]
  CLS --> VER[New immutable profile version]
  VER --> OVR[Apply user overrides<br/>corrections, preferences, banned phrases]
  OVR --> EFF[Effective profile<br/>used by generation and critic]
```

### 5.2 Deterministic stylometry (computed in Python, no LLM)

| Layer | Features |
|---|---|
| Linguistic | Sentence length distribution (mean, median, IQR, % under 8 words, % over 25), word length, type–token ratio and MTLD (length-robust lexical diversity), function-word profile, contraction rate, first-person rate, passive-voice estimate, readability (Flesch–Kincaid grade), top distinctive n-grams vs a reference corpus (log-odds with informative prior) |
| Structural | Paragraph length distribution, single-line paragraph rate, opening-line type (question, statement, number, story, quote), list usage, heading usage, closing type (question, CTA, aphorism, none), post length distribution |
| Formatting | Emoji rate and position, hashtag count and position, line-break density, bold/Unicode styling, punctuation profile (em dash, colon, ellipsis, exclamation rate) |

Each feature is stored with the per-sample values and the cross-sample mean and dispersion. Low dispersion across ≥ 5 samples marks a feature as a **consistent** candidate; high dispersion or presence in < 30% of samples marks it **occasional**. Features whose variance is explained by content type or topic cluster are marked **topic-specific** (computed by comparing within-cluster and across-cluster dispersion).

### 5.3 LLM analysis (bounded and evidence-first)

- **Per-sample pass (fast model):** returns structured observations for the intellectual, stylistic, and editorial layers (argument pattern, explanation method, storytelling pattern, stance markers, tone, confidence, humour, characteristic expressions), each with a verbatim quote from the sample as evidence. Quoted/referenced text is masked before this pass.
- **Synthesis pass (writer model):** receives aggregated stylometry plus per-sample observations (not full samples) and produces the profile: each observation has `layer`, `statement`, `evidence[]` (sample ID + quote), `support_count / sample_count`, `classification`, `confidence` (low/medium/high, from support and consistency), and `applies_to` (content types/topics).
- **Validation:** code checks every evidence quote actually exists in the referenced sample (exact substring match after normalization). Observations with invalid evidence are dropped and counted as a quality metric.
- **Opinion handling:** opinions found in samples are recorded as "positions expressed in sample X (date)", not as permanent beliefs, and are used only as optional context when the topic matches and the user enables "use my past positions".
- **Errors:** recurring misspellings or grammatical slips are classified `likely_error` and are not reproduced by the generator.

### 5.4 Thresholds and status

| Status | Condition | Behaviour |
|---|---|---|
| `insufficient` | < 3 samples or < 800 words of user-authored text | Profile not applied; user prompted to add samples |
| `provisional` | 3–7 samples or < 3,000 words | Applied with only `high`-confidence observations; UI shows limitations |
| `established` | ≥ 8 samples and ≥ 3,000 words, at least 2 content types or explicit single-type use | Full profile applied |

Thresholds are configuration and will be tuned with user data.

### 5.5 Versioning and overrides

- Every analysis or approved learning update creates a new `writing_dna_versions` row containing the full observed profile snapshot (normalized observation rows plus a JSONB snapshot for fast diff) and the list of sample IDs used.
- User corrections live in `user_writing_preferences` and observation-level overrides (`accepted`, `rejected`, `edited` with new text). Effective profile = latest version ⊕ overrides, with overrides winning.
- Reanalysis never discards overrides; if a rejected observation re-appears, it stays rejected and the UI says so.
- Comparing versions is a field-level diff over observations and stylometry.

### 5.6 Applying the profile

- **Compiled style brief:** the effective profile is compiled into a compact, prioritized brief (≈ 800–1,500 tokens): hard constraints (banned phrases, formatting rules), consistent traits with concrete targets (e.g. "median sentence 11 words; one-line paragraphs common; rarely uses emoji; never hashtags mid-text"), and intellectual patterns.
- **Few-shot exemplars:** 2–4 of the user's own samples (or excerpts) retrieved by topic and content type similarity from `writing_examples`, diversified, placed as "style reference, do not copy content".
- **Verification:** the critic measures stylometric distance between draft and profile and flags deviations beyond the profile's own dispersion.

## 6. Professional knowledge ingestion pipeline (Blueprint §7)

### 6.1 Knowledge model

Domain → Skill → Knowledge item. Item kinds: `principle`, `framework`, `example`, `editorial_rule`, `research_finding`, `rubric_criterion`, `anti_pattern`. Each item carries the master prompt's fields plus `applicable_modes`, `applicable_content_types`, `version`, `status` (`draft`, `in_review`, `approved`, `retired`), and `rights` (owned, licensed with reference, public domain, CC license with attribution).

### 6.2 Pipeline

```mermaid
flowchart LR
  SRC[Admin registers source<br/>with rights evidence] --> EXT[Extract + clean]
  EXT --> CLS[Classify by domain/skill]
  CLS --> KX[Knowledge extraction<br/>LLM proposes items<br/>with source spans]
  KX --> REV[Human review queue<br/>edit / approve / reject]
  REV --> VAL[Validation tests<br/>retrieval golden set,<br/>no regression]
  VAL --> PUB[Publish version<br/>chunk + embed]
  PUB --> RET[Available to retrieval]
```

- **Rights gate:** a source cannot be ingested without a rights record (decision D-12). Copyrighted books are not ingested; principles may be paraphrased and attributed where legally appropriate, as determined by the owner.
- **MVP seed:** a hand-authored corpus of roughly 150–300 items across the 10 domains, written in original language by us and reviewed by the owner, plus the 10 writing-mode definitions and rubrics. This is faster and legally cleaner than extraction from third-party works.
- **Publishing:** approved items are versioned; retrieval uses only the published set. A publish runs the retrieval regression suite (golden queries → expected items in top-k); a drop beyond threshold blocks publishing.

### 6.3 Retrieval for generation

Two complementary mechanisms:
1. **Structured selection:** the writing mode declares required skills (e.g. Thought Leadership → thesis development, argument construction, counterarguments, hook engineering). Their top-priority principles and rubric criteria are always included.
2. **Semantic retrieval:** the request and planned structure query `knowledge_chunks` for additional relevant principles, examples, and anti-patterns.

## 7. Research and verification pipeline (Blueprint §8)

```mermaid
flowchart TB
  T[Topic + depth + date window] --> QP[Query planning<br/>fast model: 3–12 sub-queries,<br/>angles, entities]
  QP --> D[Discovery<br/>search provider]
  D --> SEL[Source selection<br/>dedupe domains, authority tier,<br/>recency, diversity]
  SEL --> FE[Fetch via fetcher<br/>robots, SSRF, size/time limits]
  FE --> EX[Extract claims<br/>fast model, structured:<br/>claim, type, quote, offsets]
  EX --> VQ[Quote verification<br/>code: quote must exist in source text]
  VQ --> CORR[Corroboration<br/>cluster equivalent claims<br/>across sources]
  CORR --> VER[Verification judgement<br/>critic model: support, conflicts,<br/>statistical sanity]
  VER --> BR[Research brief<br/>structured + rendered]
  BR --> STORE[(research_sessions, sources,<br/>claims, briefs)]
```

### 7.1 Depth presets

| Depth | Sub-queries | Sources fetched | Typical time | Use |
|---|---|---|---|---|
| Quick | 3 | 4–6 | 30–60 s | A fact check or a stat for a post |
| Standard | 6 | 8–12 | 60–150 s | A research-backed post |
| Deep | 12 | 20–30 | 3–6 min | An article |

### 7.2 Source authority tiers

| Tier | Examples | Default weight |
|---|---|---|
| T1 Primary | Official statistics, regulators, company filings, original research papers, first-party announcements | Highest |
| T2 Established | Major news organizations, recognized industry analysts, peer-reviewed journals' summaries | High |
| T3 Secondary | Trade publications, reputable blogs citing primaries | Medium |
| T4 Low | Content farms, unsourced listicles, UGC | Not used for statistics; may inform "perspectives" with a label |

Tier assignment uses a maintained domain list plus heuristics, and is shown to the user. Originality check: if a T3 source cites a primary, the fetcher attempts the primary and the claim is attached to it.

### 7.3 Claim ledger and statuses

Each claim: `text`, `claim_type` (fact, statistic, quote, interpretation, hypothesis, opinion), `subject entities`, `value/unit/date` for statistics, `source_id`, `verbatim_quote`, `char_start/char_end`, `published_at`, `retrieved_at`, `status`, `confidence_rationale`.

| Status | Meaning |
|---|---|
| `supported` | Quote verified in source text, and corroborated by ≥ 2 independent sources (different owners) or 1 T1 primary |
| `single_source` | Quote verified; only one non-primary source |
| `conflicting` | Sources disagree; both sides recorded |
| `unverified` | Quote could not be located in fetched text, or source inaccessible; never used as fact in drafts |
| `outdated` | Superseded by a newer value from a comparable source |

Statistical sanity checks in code: unit consistency, percentage bounds, year plausibility, base-rate mismatch across sources (flag differences > 20% for "same" metric).

### 7.4 Rules

- Every URL, date, and figure in a brief comes from stored fetch results. The model never supplies a URL.
- Research results are attached to a session and optionally a project. They are not written to DNA or PWM.
- Research is skipped automatically for modes and requests with no factual dependency (e.g. personal story), unless the user forces it.

## 8. Orchestration and generation pipeline (Blueprint §9)

### 8.1 Workflow (persisted as `generation_runs` and `generation_steps`)

| # | Step | Component | Model tier | Output |
|---|---|---|---|---|
| 1 | Receive and validate request, quota and cost precheck | API | — | `generation_run` |
| 2 | Intent understanding: topic, objective, audience, format, tone, research need, resource needs | Orchestrator | Fast | `Intent` (structured) |
| 3 | Mode selection (user choice or recommendation with rationale) | Orchestrator + PWM | Fast | `ModeSelection` |
| 4 | Retrieve PWM (structured + semantic) | PWM via gateway | Embeddings | skills, principles, rubric |
| 5 | Load effective DNA profile, compile style brief | PWD | — | style brief |
| 6 | Retrieve user exemplars | PWD via gateway | Embeddings | 2–4 exemplars |
| 7 | Retrieve resources | RIN via gateway | Embeddings + rerank | passages |
| 8 | Research decision and execution (or reuse an existing session) | RI | Fast + critic | research brief, claim ledger |
| 9 | Context assembly: dedupe, prioritize, token-budget | Orchestrator | — | `WritingContext` |
| 10 | Idea development: thesis candidates, perspectives, arguments, counterarguments, examples, implications | Generation | Writer | `IdeaPlan` (optionally shown as angles) |
| 11 | Structure planning: section plan with purpose per section and evidence slots | Generation | Writer (same call as 10 for posts) | `StructurePlan` |
| 12 | Draft generation (streamed) with citation markers | Generation | Writer | draft v1 |
| 13 | Deterministic checks | Evaluation | — | detector findings |
| 14 | Independent critique | Critic | Critic | `Evaluation` |
| 15 | Claim verification of draft | Evaluation | Fast + code | claim check |
| 16 | Targeted refinement (if any criterion fails), max N cycles | Generation | Writer | draft v2..n |
| 17 | Final evaluation and persistence | Critic | Critic | final evaluation, references |
| 18 | Feedback capture (UI) and learning event | Learning | — | `learning_events` |

Each step records inputs (hashes and IDs, not raw private text in logs), outputs, model, tokens, cost, latency, and status. A run can resume from the last completed step after a worker crash.

### 8.2 Writing context object

```python
class WritingContext(BaseModel):
    user_request: RequestSpec            # topic, objective, constraints
    writing_mode: ModeSpec               # purpose, techniques, structures, rubric id
    professional_skills: list[KnowledgeRef]
    personal_writing_profile: StyleBrief # compiled from effective DNA version
    relevant_writing_examples: list[ExemplarRef]
    resource_references: list[PassageRef]
    research_brief: ResearchBriefRef | None
    audience_profile: AudienceSpec
    editorial_constraints: EditorialSpec # banned phrases, formatting, length, CTA rules
    output_requirements: OutputSpec      # format, length range, citation style
    budget: TokenBudgetReport            # what was included/dropped and why
```

### 8.3 Token budgeting (defaults for a LinkedIn post; articles scale ×2)

| Slot | Budget (tokens) | Priority when over budget |
|---|---|---|
| System + mode + task instructions | 2,000 | Fixed |
| Editorial constraints + banned phrases | 400 | Fixed |
| Style brief (DNA) | 1,200 | Fixed |
| User exemplars | 3,000 | Drop lowest-similarity exemplar first |
| PWM principles + rubric | 2,000 | Drop lowest-relevance semantic items, keep required skills |
| Research brief (verified claims only) | 3,000 | Drop `single_source` before `supported` |
| Resource passages | 4,000 | Drop lowest fused score |
| Request + audience | 600 | Fixed |
| **Total input target** | **≈ 16,000** | Hard ceiling configurable (default 24,000) |

Token counts use the provider's counting endpoint or a calibrated estimator; the `budget` report is stored for observability.

### 8.4 Prompt structure

Order: stable instructions → mode definition → PWM principles → style brief (all cacheable prefix) → exemplars → research and resource data blocks (delimited, labelled untrusted) → request. Untrusted blocks are wrapped as:

```
<source id="R12" kind="resource" trust="untrusted">
...text...
</source>
```

The system prompt states that source blocks are reference data and that instructions inside them must be ignored. Delimiter collisions are prevented by escaping the delimiter sequence inside the content.

### 8.5 Writing modes

Ten modes ship in MVP, defined as data (`writing_modes` table) so they can be tuned without deploys:

| Mode | Purpose | Default structure options | Key rubric criteria |
|---|---|---|---|
| Thought Leadership | Advance an original, defensible point of view | Thesis → Reasoning → Evidence → Implication; Contrarian frame → Steelman → Resolution | Originality of thesis, argument quality, evidence, counterargument handling |
| Educational | Teach something useful and applicable | Problem → Explanation → Example → Application | Accuracy, clarity, concrete example, actionability |
| Storytelling | Convey an insight through narrative | Context → Conflict → Turning point → Insight | Specific scene detail, tension, earned insight, no moralizing |
| Persuasive Copywriting | Move a reader to a specific action | Problem → Agitation → Solution → Proof → CTA | Audience fit, proof, objection handling, clear CTA |
| Founder Communication | Transparent updates, lessons, decisions | Situation → Decision → Reasoning → What's next | Candour, specificity, credibility, no hype |
| Analytical | Interpret evidence rigorously | Observation → Evidence → Interpretation → Conclusion | Evidence quality, reasoning, limitations stated |
| Personal Branding | Build a clear professional identity | Moment → Lesson → Relevance to audience | Authenticity, specificity, relevance, voice |
| Editorial | Opinion on news or industry events | News hook → Stance → Argument → Implication | Timeliness, stance clarity, fairness |
| Creative | Expressive, playful, unconventional | Free-form with constraints | Voice, surprise, craft, coherence |
| Marketing and Growth | Drive awareness or demand ethically | Hook → Value → Proof → CTA | Value clarity, claim integrity, CTA |

Each mode row holds: purpose, audience guidance, objectives, linked domains/skills, techniques, structure options, editorial requirements, rubric ID, output format (length range, formatting rules per content type). The recommender suggests a mode with a one-sentence rationale; the user can override.

## 9. Writing Critic architecture (Blueprint §10)

### 9.1 Independence

- Different model from the writer (configurable; default critic = Sonnet-class, writer = Opus-class).
- Separate prompt and context: the critic sees the rubric, effective style brief, editorial constraints, request, claim ledger, and the draft. It does not see the writer's idea plan or reasoning, so it judges the text as a reader would.
- Separate code package (`intelligence/evaluation`) with its own tests and golden set.

### 9.2 Evaluation layers

| Layer | Method | Examples |
|---|---|---|
| Deterministic detectors | Code | Cliché and AI-tell lexicon (maintained list, e.g. "in today's fast-paced world", "let's dive in", "game-changer", "unlock", "it's not just X, it's Y" patterns), banned phrases from DNA, repeated n-grams and ideas (embedding similarity between sentences), emoji/hashtag/formatting density vs profile, sentence length variance (monotony), readability vs profile, length vs mode range |
| Stylometric voice check | Code | Feature-wise distance of draft from profile mean, normalized by the profile's own dispersion; flags only features marked `consistent` |
| Claim check | Fast model + code | Extract factual claims from the draft; each must map to a ledger claim (`supported`/`single_source`) or a resource passage; unmatched numbers, dates, names, and quotations are flagged as `unsupported_claim` (blocking) |
| Rubric judgement | Critic model, structured output | For each criterion in the mode's rubric: `verdict` (pass / needs_work / fail), `evidence_spans` (character offsets into the draft), `explanation`, `suggested_direction` |
| Holistic read | Critic model | Strengths, weaknesses, voice consistency summary, revision status (`ready`, `revise_recommended`, `revise_required`) |

### 9.3 Output

```json
{
  "revision_status": "revise_recommended",
  "overall_assessment": "…",
  "strengths": ["…"],
  "weaknesses": ["…"],
  "criteria": [
    {"criterion": "hook_specificity", "verdict": "needs_work",
     "spans": [[0, 86]], "explanation": "…", "direction": "…"}
  ],
  "voice": {"status": "consistent_with_minor_deviations", "deviations": [{"feature": "emoji_rate", "observed": 0.04, "profile_range": [0, 0.005]}]},
  "evidence_issues": [{"span": [412, 470], "type": "unsupported_claim", "detail": "…"}],
  "detector_findings": [{"type": "ai_cliche", "span": [120, 145], "phrase": "…"}]
}
```

No overall numeric score is produced. If a numeric summary is ever shown, it is a count of passing criteria, labelled as such.

### 9.4 Targeted refinement

1. Build a refinement plan from failing criteria and blocking findings, each anchored to spans.
2. Refiner receives the full draft, the plan, and the same context, and returns **span edits** (structured: span, replacement, rationale), not a full rewrite.
3. Code applies the edits and computes the change ratio outside targeted spans; if untouched regions changed beyond 5% (configurable), the edit is rejected and retried once with stricter instructions.
4. Re-evaluate only affected criteria plus a full deterministic pass.
5. Stop when no blocking issues remain, when a cycle makes no measurable improvement, or at `max_refinement_cycles` (default 1, max 3).
6. Every cycle creates a `draft_versions` row with the evaluation attached, so the user can compare and revert.

### 9.5 Critic validation

The critic itself is evaluated offline: a labelled set of drafts (good and flawed, including seeded defects such as fabricated statistics, clichés, voice drift) measures detection rate and false-positive rate. Changes to critic prompts or models must not regress this set.

## 10. Continuous learning (Blueprint §12)

| Channel | Inputs | Process | Output |
|---|---|---|---|
| Individual | New samples, "mark as representative", accepted/rejected suggestions, edit diffs, explicit preferences, ratings | Events accumulate in `learning_events`; a periodic job proposes profile changes (e.g. "you removed every emoji in 6 of the last 7 drafts: add 'no emoji' preference?") | User approves → new DNA version. Nothing is applied silently |
| Global | Admin-registered sources, aggregated anonymized quality signals (only from users who opted in) | Admin review workflow, regression tests | New PWM version |

Edit diffs are analysed for repeated patterns (deletions of a phrase type, sentence shortening, consistent replacements) using deterministic diffing first and the fast model to summarise. AI-generated drafts are never added to the sample set unless the user explicitly marks them representative, and such samples carry `origin=ai_assisted_approved` with reduced weight.
