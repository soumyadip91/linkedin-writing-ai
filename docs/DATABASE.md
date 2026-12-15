# Database Design

**Status:** Phase 0 draft, awaiting approval
**Blueprint section covered:** 11 (Database schema and ER diagram)
**Engine:** PostgreSQL 16 or newer with `pgvector` ≥ 0.8, `pg_trgm`, `citext`, `pgcrypto`. Migrations with Alembic from the first commit.

---

## 1. Conventions

| Convention | Rule |
|---|---|
| Primary keys | `id uuid` generated as UUIDv7 in the application (time-ordered, index-friendly, non-enumerable) |
| Tenancy | Every user-owned table has `workspace_id uuid NOT NULL` (FK `workspaces.id ON DELETE CASCADE`) and, where meaningful, `created_by uuid` (FK `users.id`). In MVP each user has exactly one personal workspace; the column makes teams possible later without a data migration (decision D-04) |
| Timestamps | `created_at timestamptz NOT NULL DEFAULT now()`, `updated_at timestamptz NOT NULL` (trigger-maintained); `deleted_at timestamptz NULL` only where soft delete is justified (listed per table) |
| Enumerations | PostgreSQL `text` with `CHECK` constraints (easier to migrate than native enums) mirrored by Python `StrEnum` |
| JSONB | Used only for genuinely schemaless or snapshot data (provider metadata, version snapshots, structured AI outputs kept for audit). Anything we filter, join, or constrain on is a column |
| Text search | Generated `tsvector` columns (`english` config) with GIN indexes |
| Vectors | `vector(1024)` for the default embedding model (Voyage `voyage-4`, 1024 dimensions; decision D-03). Each embedding row records `embedding_model`; HNSW index with `vector_cosine_ops` (`m=16`, `ef_construction=64`, tuned later) |
| Ownership checks | Repositories require a `WorkspaceScope`; plus PostgreSQL Row-Level Security (section 6) |
| Deletion | Hard delete by default with `ON DELETE CASCADE` from the owning aggregate; object-storage blobs removed by a purge job keyed on an outbox table; soft delete only for content the user may want to restore (drafts, resources: 30-day trash) |
| Naming | snake_case, plural table names, FK columns `<entity>_id`, index names `ix_<table>__<cols>`, unique `uq_<table>__<cols>` |

## 2. Entity overview

| Domain | Tables |
|---|---|
| Identity and access | `users`, `user_profiles`, `workspaces`, `workspace_members`, `roles`, `permissions`, `role_permissions`, `user_roles`, `authentication_sessions`, `email_tokens` |
| Personal Writing DNA | `uploaded_documents`, `writing_examples`, `document_segments`, `document_segment_embeddings`, `writing_dna_profiles`, `writing_dna_versions`, `dna_observations`, `dna_observation_overrides`, `user_writing_preferences` |
| Professional mastery | `professional_domains`, `professional_skills`, `knowledge_resources`, `knowledge_items`, `knowledge_item_versions`, `knowledge_chunks`, `knowledge_embeddings`, `writing_modes`, `rubrics`, `rubric_criteria` |
| Resources | `resources`, `resource_files`, `resource_urls`, `resource_metadata`, `resource_categories`, `resource_tags`, `resource_tag_links`, `resource_collections`, `resource_collection_items`, `resource_segments`, `resource_embeddings`, `resource_processing_jobs`, `resource_usage_permissions`, `resource_permission_projects`, `resource_generation_references` |
| Research | `research_sessions`, `research_sources`, `research_claims`, `research_claim_sources`, `research_briefs` |
| Generation and evaluation | `content_projects`, `generation_runs`, `generation_steps`, `generated_drafts`, `draft_versions`, `draft_knowledge_references`, `draft_claim_references`, `writing_evaluations`, `user_feedback`, `learning_events` |
| Infrastructure | `background_jobs`, `audit_logs`, `usage_records`, `ai_usage`, `quotas`, `feature_flags`, `storage_purge_queue` |

Tables added beyond the master prompt's list, with justification:

| Added table | Why |
|---|---|
| `workspaces`, `workspace_members` | Tenancy boundary that survives a later move to teams/agencies |
| `role_permissions`, `user_roles` | Normalized RBAC join tables |
| `email_tokens` | Verification and password-reset tokens (hashed, single use) |
| `document_segment_embeddings` | Embeddings for DNA samples, kept separate from resource embeddings (corpus separation) |
| `dna_observations`, `dna_observation_overrides` | Normalized, evidence-bearing observations and user corrections instead of one large JSON blob |
| `knowledge_items`, `knowledge_item_versions` | The prompt's "knowledge item" with full version history; `knowledge_chunks` are derived for retrieval |
| `writing_modes`, `rubrics`, `rubric_criteria` | Modes and rubrics as data, tunable without deploys |
| `resource_tag_links`, `resource_permission_projects` | Many-to-many joins |
| `research_claim_sources` | A claim may be corroborated by several sources |
| `generation_runs`, `generation_steps` | Observable, resumable orchestrator state with per-step cost |
| `draft_knowledge_references`, `draft_claim_references` | Provenance of PWM items and research claims used in a draft |
| `ai_usage`, `quotas` | Per-call metering and plan limits |
| `storage_purge_queue` | Reliable deletion of object-storage blobs after DB deletes |

## 3. ER diagrams

Split by domain for readability. `WS` = `workspaces`.

### 3.1 Identity, access, and tenancy

```mermaid
erDiagram
  users ||--|| user_profiles : has
  users ||--o{ workspace_members : joins
  workspaces ||--o{ workspace_members : contains
  users ||--o{ user_roles : assigned
  roles ||--o{ user_roles : grants
  roles ||--o{ role_permissions : includes
  permissions ||--o{ role_permissions : in
  users ||--o{ authentication_sessions : opens
  users ||--o{ email_tokens : receives
  workspaces ||--o{ quotas : limited_by
  workspaces ||--o{ usage_records : accrues
  users ||--o{ audit_logs : acts

  users {
    uuid id PK
    citext email UK
    text password_hash
    timestamptz email_verified_at
    text status
    timestamptz last_login_at
  }
  workspaces {
    uuid id PK
    text name
    text kind "personal|team"
    uuid owner_user_id FK
    text plan
  }
  workspace_members {
    uuid workspace_id PK, FK
    uuid user_id PK, FK
    text role "owner|editor|viewer"
  }
  authentication_sessions {
    uuid id PK
    uuid user_id FK
    bytea refresh_token_hash UK
    uuid family_id
    timestamptz expires_at
    timestamptz revoked_at
    inet ip
    text user_agent
  }
```

### 3.2 Personal Writing DNA

```mermaid
erDiagram
  workspaces ||--o{ uploaded_documents : owns
  workspaces ||--|| writing_dna_profiles : has
  uploaded_documents ||--o{ writing_examples : yields
  writing_examples ||--o{ document_segments : split_into
  document_segments ||--o{ document_segment_embeddings : embedded_as
  writing_dna_profiles ||--o{ writing_dna_versions : versioned_as
  writing_dna_versions ||--o{ dna_observations : contains
  dna_observations ||--o| dna_observation_overrides : corrected_by
  writing_dna_profiles ||--o{ user_writing_preferences : refined_by
  generated_drafts ||--o| writing_examples : promoted_to

  writing_examples {
    uuid id PK
    uuid workspace_id FK
    uuid uploaded_document_id FK "nullable (pasted text)"
    uuid source_draft_id FK "nullable (marked representative)"
    text content_type "post|article|essay|other"
    text authorship "self|co_written|ai_assisted_approved"
    text body
    text body_for_analysis "quotes masked"
    int word_count
    bytea content_hash
    bool included_in_analysis
  }
  writing_dna_versions {
    uuid id PK
    uuid profile_id FK
    int version_number
    text status "insufficient|provisional|established"
    jsonb stylometry
    jsonb snapshot
    uuid_array sample_ids
    text trigger "initial|reanalysis|learning_update"
  }
  dna_observations {
    uuid id PK
    uuid version_id FK
    text layer
    text statement
    text classification
    text confidence
    int support_count
    int sample_count
    jsonb evidence
    text_array applies_to
  }
```

### 3.3 Resources

```mermaid
erDiagram
  workspaces ||--o{ resources : owns
  resources ||--o| resource_files : file
  resources ||--o| resource_urls : url
  resources ||--o| resource_metadata : metadata
  resource_categories ||--o{ resources : categorizes
  resources ||--o{ resource_tag_links : tagged
  resource_tags ||--o{ resource_tag_links : applied
  resource_collections ||--o{ resource_collection_items : contains
  resources ||--o{ resource_collection_items : member_of
  resources ||--o{ resource_segments : split_into
  resource_segments ||--o{ resource_embeddings : embedded_as
  resources ||--o{ resource_processing_jobs : processed_by
  resources ||--|| resource_usage_permissions : governed_by
  resource_usage_permissions ||--o{ resource_permission_projects : scoped_to
  content_projects ||--o{ resource_permission_projects : allowed_in
  resource_segments ||--o{ resource_generation_references : cited_in
  draft_versions ||--o{ resource_generation_references : cites

  resources {
    uuid id PK
    uuid workspace_id FK
    text resource_type "document|website|research|writing_reference|note"
    text title
    text description
    uuid category_id FK
    text_array usage_classifications
    text processing_status
    text error_code
    bytea content_hash
    text extracted_text_key "object storage key"
    tsvector search_tsv
    timestamptz deleted_at
  }
  resource_segments {
    uuid id PK
    uuid resource_id FK
    uuid workspace_id FK
    int ordinal
    text text
    text heading_path
    int page
    int char_start
    int char_end
    int token_count
    tsvector tsv
  }
  resource_embeddings {
    uuid segment_id PK, FK
    text embedding_model PK
    uuid workspace_id FK
    vector embedding "1024"
  }
```

### 3.4 Professional mastery (global, no workspace)

```mermaid
erDiagram
  professional_domains ||--o{ professional_skills : contains
  professional_skills ||--o{ knowledge_items : organizes
  knowledge_resources ||--o{ knowledge_items : sourced_from
  knowledge_items ||--o{ knowledge_item_versions : versioned_as
  knowledge_item_versions ||--o{ knowledge_chunks : chunked_into
  knowledge_chunks ||--o{ knowledge_embeddings : embedded_as
  writing_modes }o--o{ professional_skills : requires
  writing_modes ||--|| rubrics : evaluated_by
  rubrics ||--o{ rubric_criteria : defines

  knowledge_items {
    uuid id PK
    uuid skill_id FK
    text kind "principle|framework|example|editorial_rule|research_finding|rubric_criterion|anti_pattern"
    uuid current_version_id FK
    text status "draft|in_review|approved|retired"
  }
  knowledge_item_versions {
    uuid id PK
    uuid knowledge_item_id FK
    int version
    text principle
    text explanation
    text application
    jsonb examples
    text limitations
    uuid knowledge_resource_id FK
    text source_type
    text validation_status
    uuid approved_by FK
    timestamptz approved_at
  }
  knowledge_resources {
    uuid id PK
    text title
    text rights "owned|licensed|public_domain|cc_by|cc_by_sa"
    text rights_evidence
    text source_url
  }
```

### 3.5 Research, generation, evaluation, learning

```mermaid
erDiagram
  workspaces ||--o{ content_projects : owns
  content_projects ||--o{ generation_runs : runs
  generation_runs ||--o{ generation_steps : steps
  content_projects ||--o{ generated_drafts : contains
  generated_drafts ||--o{ draft_versions : versioned_as
  draft_versions ||--o{ writing_evaluations : evaluated_by
  draft_versions ||--o{ draft_knowledge_references : uses_pwm
  draft_versions ||--o{ draft_claim_references : cites_claims
  research_sessions ||--o{ research_sources : found
  research_sessions ||--o{ research_claims : extracted
  research_claims ||--o{ research_claim_sources : supported_by
  research_sources ||--o{ research_claim_sources : supports
  research_sessions ||--o| research_briefs : summarized_in
  content_projects ||--o{ research_sessions : uses
  research_claims ||--o{ draft_claim_references : cited_in
  draft_versions ||--o{ user_feedback : receives
  user_feedback ||--o{ learning_events : produces
  writing_modes ||--o{ generation_runs : selected_for
  writing_dna_versions ||--o{ generation_runs : applied_in

  generation_runs {
    uuid id PK
    uuid workspace_id FK
    uuid project_id FK
    uuid mode_id FK
    uuid dna_version_id FK
    uuid research_session_id FK
    jsonb request
    jsonb context_budget_report
    text status
    numeric cost_usd
  }
  research_claims {
    uuid id PK
    uuid session_id FK
    text claim_text
    text claim_type
    text status
    numeric value
    text unit
    date value_date
  }
  research_claim_sources {
    uuid claim_id PK, FK
    uuid source_id PK, FK
    text verbatim_quote
    int char_start
    int char_end
    bool quote_verified
  }
  draft_versions {
    uuid id PK
    uuid draft_id FK
    int version_number
    text origin "ai_generate|ai_refine|user_edit|restore"
    jsonb doc "editor JSON"
    text plain_text
    uuid generation_run_id FK
  }
```

## 4. Table specifications

Columns `id`, `created_at`, `updated_at` are implied for every table unless noted. "WS" means the table has `workspace_id NOT NULL` with FK and index.

### 4.1 Identity and access

| Table | Key columns | Constraints and indexes | Delete behaviour |
|---|---|---|---|
| `users` | `email citext`, `password_hash text` (Argon2id), `email_verified_at`, `status` (`active`, `locked`, `pending_deletion`, `deleted`), `failed_login_count`, `locked_until`, `last_login_at` | `uq_users__email`; check status | Account deletion: status `pending_deletion` → purge job hard-deletes, cascades to workspace content |
| `user_profiles` | `user_id` (PK, FK), `display_name`, `headline`, `industry`, `default_mode_id`, `default_audience`, `timezone`, `ai_training_opt_in bool DEFAULT false` | — | Cascade with user |
| `workspaces` | `name`, `kind`, `owner_user_id`, `plan` | `ix_workspaces__owner_user_id` | Cascade all WS data |
| `workspace_members` | PK (`workspace_id`, `user_id`), `role` | — | Cascade |
| `roles` | `name` (`user`, `admin`, `support`) | `uq_roles__name` | Restrict |
| `permissions` | `code` (e.g. `mastery.write`, `mastery.approve`, `jobs.view_all`) | `uq_permissions__code` | Restrict |
| `role_permissions`, `user_roles` | Composite PKs | — | Cascade |
| `authentication_sessions` | `user_id`, `refresh_token_hash` (SHA-256), `family_id` (rotation family), `expires_at`, `revoked_at`, `revoked_reason`, `ip`, `user_agent`, `last_used_at` | `uq_…__refresh_token_hash`; `ix_…__user_id`; partial index on active | Cascade; expired rows purged daily |
| `email_tokens` | `user_id`, `purpose` (`verify_email`, `reset_password`), `token_hash`, `expires_at`, `used_at` | `uq_…__token_hash` | Cascade |

### 4.2 Personal Writing DNA

| Table | Key columns | Constraints and indexes | Notes |
|---|---|---|---|
| `uploaded_documents` (WS) | `filename`, `mime_type`, `size_bytes`, `storage_key`, `content_hash`, `status`, `error_code`, `purpose` (`writing_sample`) | `uq_…__workspace_id_content_hash` | Original files for DNA samples. Served by `/documents` endpoints |
| `writing_examples` (WS) | `uploaded_document_id NULL`, `source_draft_id NULL`, `title`, `content_type`, `topic`, `authorship`, `written_at NULL`, `body`, `body_for_analysis`, `word_count`, `content_hash`, `included_in_analysis`, `quote_spans jsonb` | `uq_…__workspace_id_content_hash`; `ix_…__workspace_id_content_type` | Body stored in DB (posts/articles are small; articles capped at 50k chars) |
| `document_segments` (WS) | `writing_example_id`, `ordinal`, `text`, `char_start`, `char_end`, `token_count`, `tsv` | `uq_…__example_ordinal`; GIN on `tsv` | Segments of samples |
| `document_segment_embeddings` (WS) | PK (`segment_id`, `embedding_model`), `embedding vector(1024)` | HNSW cosine; `ix_…__workspace_id` | Corpus: personal samples only |
| `writing_dna_profiles` (WS) | `current_version_id NULL`, `status`, `last_analyzed_at` | `uq_…__workspace_id` (one profile per workspace in MVP; personas later add `persona_id`) | — |
| `writing_dna_versions` | `profile_id`, `version_number`, `status`, `trigger`, `stylometry jsonb`, `snapshot jsonb`, `sample_ids uuid[]`, `model_info jsonb`, `analysis_job_id` | `uq_…__profile_version`; immutable (no UPDATE grant on content columns; enforced by trigger) | Never overwritten |
| `dna_observations` | `version_id`, `layer` (`linguistic`, `structural`, `stylistic`, `intellectual`, `editorial`), `key`, `statement`, `classification`, `confidence`, `support_count`, `sample_count`, `evidence jsonb` (list of {example_id, quote, char_start, char_end}), `applies_to text[]` | `ix_…__version_layer`; check enums | Immutable with version |
| `dna_observation_overrides` (WS) | `observation_key`, `action` (`accept`, `reject`, `edit`), `edited_statement`, `reason` | `uq_…__workspace_id_observation_key` | Keyed by stable `key`, so overrides survive reanalysis |
| `user_writing_preferences` (WS) | `kind` (`banned_phrase`, `formatting_rule`, `preference`, `content_rule`), `value`, `source` (`explicit`, `learned_approved`), `active` | `ix_…__workspace_id_kind` | Explicit preferences override observations |

### 4.3 Professional mastery (global)

| Table | Key columns | Constraints and indexes |
|---|---|---|
| `professional_domains` | `slug`, `name`, `description`, `sort_order` | `uq_…__slug` |
| `professional_skills` | `domain_id`, `slug`, `name`, `description` | `uq_…__domain_slug` |
| `knowledge_resources` | `title`, `author`, `publisher`, `source_url`, `rights`, `rights_evidence`, `license_url`, `storage_key`, `registered_by` | Check rights enum |
| `knowledge_items` | `skill_id`, `kind`, `status`, `current_version_id`, `priority` | `ix_…__skill_status` |
| `knowledge_item_versions` | `knowledge_item_id`, `version`, `principle`, `explanation`, `application`, `examples jsonb`, `limitations`, `knowledge_resource_id`, `source_type`, `applicable_modes text[]`, `applicable_content_types text[]`, `validation_status`, `created_by`, `approved_by`, `approved_at`, `change_note` | `uq_…__item_version`; immutable after approval |
| `knowledge_chunks` | `item_version_id`, `text`, `tsv`, `token_count` | GIN `tsv` |
| `knowledge_embeddings` | PK (`chunk_id`, `embedding_model`), `embedding vector(1024)` | HNSW cosine |
| `writing_modes` | `slug`, `name`, `purpose`, `audience_guidance`, `objectives jsonb`, `techniques jsonb`, `structures jsonb`, `editorial_requirements jsonb`, `output_format jsonb`, `rubric_id`, `version`, `active` | `uq_…__slug_version` |
| `writing_mode_skills` | PK (`mode_id`, `skill_id`), `required bool` | — |
| `rubrics`, `rubric_criteria` | criteria: `rubric_id`, `key`, `description`, `blocking bool`, `guidance`, `sort_order` | `uq_…__rubric_key` |

### 4.4 Resources

| Table | Key columns | Constraints and indexes | Notes |
|---|---|---|---|
| `resources` (WS) | `resource_type`, `title`, `description`, `category_id`, `usage_classifications text[]`, `processing_status`, `error_code`, `error_message`, `retryable`, `content_hash`, `extracted_text_key`, `language`, `token_count`, `user_notes`, `search_tsv` (title + description + notes), `deleted_at` | `uq_…__workspace_id_content_hash WHERE deleted_at IS NULL`; GIN `search_tsv`; GIN `usage_classifications`; `ix_…__workspace_id_status`; trigram on `title` | Soft delete (30-day trash) |
| `resource_files` | `resource_id` (PK/FK), `original_filename`, `mime_type`, `size_bytes`, `storage_key`, `page_count` | — | |
| `resource_urls` | `resource_id` (PK/FK), `original_url`, `normalized_url`, `final_url`, `http_status`, `retrieved_at`, `robots_allowed`, `snapshot_key` | `uq_…__workspace_normalized_url` (via join on resources.workspace_id, implemented with a denormalized `workspace_id` column) | |
| `resource_metadata` | `resource_id` (PK/FK), `author`, `publisher`, `published_at`, `site_name`, `doi`, `extra jsonb` | — | Never invented; null if unknown |
| `resource_categories` (WS, nullable for system defaults) | `name`, `slug`, `is_system` | `uq_…__workspace_slug` | System categories seeded |
| `resource_tags` (WS) | `name` | `uq_…__workspace_lower_name` | |
| `resource_tag_links` | PK (`resource_id`, `tag_id`) | — | |
| `resource_collections` (WS) | `name`, `description`, `parent_id NULL` | `uq_…__workspace_parent_name` | Folders via `parent_id` |
| `resource_collection_items` | PK (`collection_id`, `resource_id`), `added_at` | — | |
| `resource_segments` (WS) | `resource_id`, `ordinal`, `text`, `heading_path`, `page`, `char_start`, `char_end`, `token_count`, `tsv` | `uq_…__resource_ordinal`; GIN `tsv`; `ix_…__workspace_id` | Denormalized `workspace_id` for fast filtered search and RLS |
| `resource_embeddings` (WS) | PK (`segment_id`, `embedding_model`), `embedding vector(1024)` | HNSW cosine; btree `workspace_id` | |
| `resource_processing_jobs` | `resource_id`, `background_job_id`, `stage`, `attempt`, `status`, `error_code`, `started_at`, `finished_at` | `ix_…__resource_id` | History of each processing attempt |
| `resource_usage_permissions` | `resource_id` (PK/FK), `scope` (`all_projects`, `selected_projects`, `collection_only`), `allowed_systems text[]`, `excluded_systems text[]` | Check enums | One row per resource |
| `resource_permission_projects` | PK (`resource_id`, `project_id`) | — | Used when scope = `selected_projects` |
| `resource_generation_references` (WS) | `draft_version_id`, `resource_id`, `segment_id`, `purpose` (`evidence`, `brand`, `audience`, `craft`, `contrast`), `used_span jsonb`, `retrieval_score` | `ix_…__resource_id`; `ix_…__draft_version_id` | Powers usage history |

### 4.5 Research

| Table | Key columns | Constraints and indexes |
|---|---|---|
| `research_sessions` (WS) | `project_id NULL`, `topic`, `depth`, `date_window`, `status`, `provider`, `query_plan jsonb`, `started_at`, `finished_at`, `cost_usd`, `background_job_id` | `ix_…__workspace_created` |
| `research_sources` (WS) | `session_id`, `url`, `normalized_url`, `title`, `publisher`, `author`, `published_at`, `retrieved_at`, `authority_tier`, `fetch_status`, `snapshot_key`, `content_hash`, `search_rank`, `saved_resource_id NULL` | `uq_…__session_normalized_url` |
| `research_claims` (WS) | `session_id`, `claim_text`, `claim_type`, `status`, `value numeric NULL`, `unit`, `value_date`, `entities text[]`, `rationale` | `ix_…__session_status` |
| `research_claim_sources` | PK (`claim_id`, `source_id`), `verbatim_quote`, `char_start`, `char_end`, `quote_verified bool`, `stance` (`supports`, `contradicts`) | — |
| `research_briefs` (WS) | `session_id` (unique), `brief jsonb` (structured: findings, facts, statistics, perspectives, opportunities, arguments; each item references claim IDs), `rendered_markdown`, `model_info` | `uq_…__session_id` |

### 4.6 Generation, evaluation, learning

| Table | Key columns | Constraints and indexes |
|---|---|---|
| `content_projects` (WS) | `title`, `content_type`, `mode_id`, `audience jsonb`, `status`, `deleted_at` | `ix_…__workspace_updated` |
| `generation_runs` (WS) | `project_id`, `kind` (`generate`, `refine`, `evaluate_only`, `dna_test`), `mode_id`, `dna_version_id NULL`, `research_session_id NULL`, `request jsonb`, `context_budget_report jsonb`, `status`, `error_code`, `cost_usd`, `tokens_in`, `tokens_out`, `background_job_id` | `ix_…__project_created` |
| `generation_steps` | `run_id`, `step_key`, `ordinal`, `status`, `model`, `provider`, `input_ref jsonb`, `output jsonb`, `tokens jsonb`, `cost_usd`, `latency_ms`, `error_code`, `started_at`, `finished_at` | `uq_…__run_step_key` (idempotency) |
| `generated_drafts` (WS) | `project_id`, `current_version_id`, `title`, `status` (`draft`, `final`, `exported`), `representative bool`, `deleted_at` | `ix_…__project_id` |
| `draft_versions` (WS) | `draft_id`, `version_number`, `origin`, `doc jsonb` (Tiptap JSON), `plain_text`, `generation_run_id NULL`, `parent_version_id NULL`, `created_by` | `uq_…__draft_version`; GIN `to_tsvector(plain_text)` |
| `draft_knowledge_references` | PK (`draft_version_id`, `knowledge_item_version_id`), `purpose` | — |
| `draft_claim_references` | PK (`draft_version_id`, `claim_id`), `marker`, `span jsonb` | — |
| `writing_evaluations` (WS) | `draft_version_id`, `rubric_id`, `revision_status`, `result jsonb` (full structured output), `critic_model`, `generation_run_id` | `ix_…__draft_version_id` |
| `evaluation_findings` (WS) | `evaluation_id`, `criterion_key NULL`, `type`, `verdict`, `span_start`, `span_end`, `blocking`, `explanation`, `resolved_in_version_id NULL` | `ix_…__evaluation_id`; enables analytics on recurring weaknesses |
| `user_feedback` (WS) | `draft_version_id NULL`, `target_type`, `target_id`, `kind` (`rating`, `thumbs`, `suggestion_accepted`, `suggestion_rejected`, `comment`, `edit_diff`), `value jsonb` | `ix_…__workspace_created` |
| `learning_events` (WS) | `source_feedback_id NULL`, `event_type`, `payload jsonb`, `status` (`observed`, `proposed`, `approved`, `rejected`, `applied`), `resulting_dna_version_id NULL` | `ix_…__workspace_status` |

### 4.7 Infrastructure

| Table | Key columns | Notes |
|---|---|---|
| `background_jobs` (WS, nullable for system jobs) | `type`, `queue`, `status`, `progress_pct`, `current_step`, `message`, `attempts`, `max_attempts`, `idempotency_key`, `payload jsonb`, `error_code`, `error_message`, `error_detail_ref`, `dead_lettered`, `enqueued_at`, `started_at`, `heartbeat_at`, `finished_at`, `created_by` | `uq_…__idempotency_key`; partial index on `status IN ('pending','running','retrying')` |
| `audit_logs` | `actor_user_id`, `workspace_id NULL`, `action`, `target_type`, `target_id`, `ip`, `user_agent`, `request_id`, `metadata jsonb` | Append-only (INSERT-only grant); monthly partitions; retained 1 year |
| `ai_usage` (WS) | `user_id`, `job_id`, `run_id`, `step_key`, `task`, `provider`, `model`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`, `search_calls`, `cost_usd`, `price_table_version`, `latency_ms`, `outcome` | Monthly partitions |
| `usage_records` (WS) | `period` (month), `metric` (`generations`, `research_runs`, `storage_bytes`, `ai_cost_usd`, …), `value` | `uq_…__workspace_period_metric`; rolled up from `ai_usage` |
| `quotas` (WS) | `metric`, `limit_value`, `period` | Plan defaults + overrides |
| `feature_flags` | `key`, `workspace_id NULL`, `enabled` | — |
| `storage_purge_queue` | `storage_key`, `reason`, `not_before`, `attempts`, `done_at` | Outbox for blob deletion |

## 5. Indexing and vector strategy

- **HNSW** on each embedding table (`vector_cosine_ops`). Query sets `hnsw.ef_search` (default 40, raised to 100 for generation retrieval) and `hnsw.iterative_scan = relaxed_order` so permission-filtered queries still return enough rows.
- **Filter columns** (`workspace_id`) are denormalized onto embedding rows to filter without joins; composite B-tree indexes support exact-search plans for small workspaces.
- **Dimension policy:** one embedding model per corpus at a time; migrations to a new model write rows with a new `embedding_model` value in the background, then switch the active model in config, then delete old rows. If the new model has a different dimension, a new column/table is added by Alembic migration (pgvector columns have fixed dimensions).
- **Capacity note:** 1024-dim float32 vectors are ~4 KB each. 10 million segments ≈ 40 GB of vectors plus HNSW overhead. At that point, `halfvec` (2 KB) or binary quantization with rescoring is the planned optimisation, evaluated against the retrieval golden set before adoption.
- **Full-text:** generated `tsvector` columns with weights (title A, headings B, body C); `websearch_to_tsquery` for user queries.

## 6. Row-Level Security (defense in depth)

Application-layer checks are primary. RLS ensures that a missed check cannot leak data (decision D-04).

```sql
ALTER TABLE resources ENABLE ROW LEVEL SECURITY;
ALTER TABLE resources FORCE ROW LEVEL SECURITY;

CREATE POLICY workspace_isolation ON resources
  USING (workspace_id = current_setting('app.workspace_id')::uuid)
  WITH CHECK (workspace_id = current_setting('app.workspace_id')::uuid);
```

- The API and workers connect as role `app_rw` (no `BYPASSRLS`). Each transaction runs `SET LOCAL app.workspace_id = …` from the authenticated scope.
- Global PWM tables have no RLS; write access is restricted to a separate `app_admin` path guarded by RBAC.
- Migrations run as `app_owner`. Maintenance jobs that legitimately span workspaces (purges, rollups) use `app_maintenance` with `BYPASSRLS` and are audited.
- A CI test enumerates all tables with a `workspace_id` column and fails if any lacks RLS policies.

## 7. Data lifecycle

| Event | Behaviour |
|---|---|
| Resource deleted | Soft delete (hidden, excluded from retrieval immediately); hard delete after 30 days or on "delete permanently": segments, embeddings, references cascade; blobs enqueued in `storage_purge_queue` |
| Sample removed | Hard delete of sample, segments, embeddings; existing DNA versions keep `sample_ids` (historical record) but the UI marks the sample as removed; user is offered reanalysis |
| DNA delete-all | Hard delete profile, versions, observations, overrides, preferences, samples, uploaded documents; audit entry retained without content |
| Account deletion | Status `pending_deletion`, sessions revoked, then purge job deletes the workspace aggregate and user row within 24 h; backups age out within the retention window |
| Data export | Background job builds a ZIP (JSON + Markdown + original files) in object storage; presigned URL valid 24 h; export file purged after 7 days |

## 8. Migration policy

- Alembic autogenerate is a starting point; every migration is reviewed and hand-edited.
- Expand → migrate → contract for breaking changes; no destructive change in the same release as code that stops using a column.
- Large index builds use `CREATE INDEX CONCURRENTLY` in a separate migration with `transaction_per_migration`.
- CI runs `alembic upgrade head` on an empty database and `alembic downgrade -1 / upgrade head` round-trip for the latest migration.
