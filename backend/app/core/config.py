"""Centralised, environment-driven configuration.

All settings come from environment variables (optionally a local `.env` file that is never
committed). Startup validation fails fast on unsafe production configuration.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class EmailBackend(StrEnum):
    SMTP = "smtp"
    MEMORY = "memory"  # test only: keeps messages in process memory


class StorageBackend(StrEnum):
    LOCAL = "local"
    S3 = "s3"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- application ---
    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "Writing Intelligence"
    frontend_url: str = "http://localhost:3000"
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])
    log_level: str = "INFO"
    log_json: bool = True
    # The deployed build, for error reports and /metrics (set from the image's git SHA).
    # Defaults to the deployed commit on platforms that expose it (Render: RENDER_GIT_COMMIT).
    release: str | None = Field(default=None, validation_alias=AliasChoices("RELEASE", "RENDER_GIT_COMMIT"))

    # --- observability (Phase 9) ---
    # /metrics answers only with `Authorization: Bearer <METRICS_TOKEN>`; unset, the endpoint does not exist.
    metrics_token: SecretStr | None = None
    # Error reporting to Sentry; unset, nothing is sent anywhere.
    sentry_dsn: SecretStr | None = None
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)

    # --- database / redis ---
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/writing_ai"
    database_pool_size: int = 10
    database_max_overflow: int = 10
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str | None = None

    # --- security ---
    jwt_secret: SecretStr = SecretStr("dev-only-change-me-dev-only-change-me-0000")
    jwt_algorithm: str = "HS256"
    access_token_ttl_seconds: int = 600
    refresh_token_ttl_seconds: int = 14 * 24 * 3600
    refresh_token_absolute_ttl_seconds: int = 30 * 24 * 3600
    refresh_reuse_grace_seconds: int = 15
    cookie_secure: bool = False
    access_cookie_name: str = "wi_access"
    refresh_cookie_name: str = "wi_refresh"
    csrf_cookie_name: str = "wi_csrf"
    cookie_domain: str | None = None
    password_min_length: int = 12
    password_max_length: int = 128
    login_max_failures_before_lock: int = 5
    login_lock_base_seconds: int = 900
    email_token_verify_ttl_seconds: int = 48 * 3600
    email_token_reset_ttl_seconds: int = 30 * 60
    argon2_time_cost: int = 3
    argon2_memory_cost_kib: int = 65536
    argon2_parallelism: int = 1

    # --- rate limits (requests per window) ---
    rate_limit_enabled: bool = True
    # How many proxies in front of the API append to X-Forwarded-For (docs/runbooks/deploy.md). 0 = use the TCP
    # peer. Behind the web app's /api proxy the peer is the web server, so without this every user shares one
    # rate-limit bucket. Only safe when the API is not reachable except through those proxies.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

    # --- email ---
    email_backend: EmailBackend = EmailBackend.SMTP
    email_from: str = "Writing Intelligence <no-reply@localhost>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = False

    # --- AI providers (optional until the features that need them) ---
    anthropic_api_key: SecretStr | None = None
    ai_model_writer: str = "claude-opus-5-5"
    ai_model_critic: str = "claude-sonnet-5-5"
    ai_model_fast: str = "claude-haiku-5-5"
    ai_tasks_file: str = "config/ai_tasks.yaml"
    ai_pricing_file: str = "config/pricing.yaml"
    ai_request_cost_ceiling_usd: float = 2.0

    # --- embeddings and rerank (Voyage; optional until search features are used) ---
    voyage_api_key: SecretStr | None = None
    voyage_base_url: str = "https://api.voyageai.com/v1"
    embedding_model: str = "voyage-4"
    embedding_dimensions: int = 1024
    rerank_model: str = "rerank-3"

    # --- jobs ---
    job_outbox_stale_seconds: int = 60
    job_heartbeat_stale_seconds: int = 300

    # --- object storage ---
    storage_backend: StorageBackend = StorageBackend.LOCAL
    storage_local_dir: str = ".data/objects"
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str = "us-east-1"
    s3_access_key_id: str | None = None
    s3_secret_access_key: SecretStr | None = None
    download_url_ttl_seconds: int = 300

    # --- resources ---
    upload_max_bytes: int = 25 * 1024 * 1024
    pdf_max_pages: int = 500
    parser_timeout_seconds: int = 60
    parser_memory_limit_mb: int = 1024
    docx_max_uncompressed_bytes: int = 100 * 1024 * 1024
    docx_max_entries: int = 2000
    resource_max_extracted_chars: int = 2_000_000
    workspace_max_resources: int = 2000
    workspace_max_storage_bytes: int = 5 * 1024 * 1024 * 1024

    # --- writing DNA (thresholds are configuration; docs/INTELLIGENCE.md §5.4) ---
    dna_sample_max_chars: int = 50_000
    dna_min_samples: int = 3
    dna_min_words: int = 800
    dna_established_samples: int = 8
    dna_established_words: int = 3000
    dna_max_samples_per_analysis: int = 60
    dna_analysis_concurrency: int = 4
    workspace_max_writing_samples: int = 500

    # --- professional writing mastery (docs/INTELLIGENCE.md §6) ---
    # Publishing is blocked when golden-set mean recall falls below the floor or drops by more than the tolerance
    # compared with the active publication on the same queries.
    mastery_min_recall: float = 0.6
    mastery_regression_tolerance: float = 0.05
    # Items always included per required skill when a writing mode is given.
    mastery_structured_per_skill: int = 2

    # --- research (docs/INTELLIGENCE.md §4; search via Tavily per D-07) ---
    tavily_api_key: SecretStr | None = None
    tavily_base_url: str = "https://api.tavily.com"
    tavily_timeout_seconds: float = 20.0
    # Billed cost of one search call, recorded per research session (Tavily basic search = 1 credit).
    search_cost_per_call_usd: float = 0.008
    research_max_runs_per_month: int = 60
    research_max_active_runs: int = 2
    research_fetch_concurrency: int = 4
    research_max_source_chars: int = 60_000
    research_max_claims_per_source: int = 12
    # Two statistics on the same metric conflict when they differ by more than this fraction.
    research_conflict_tolerance: float = 0.2

    # --- generation (docs/INTELLIGENCE.md §8) ---
    generation_max_runs_per_month: int = 200
    generation_max_active_runs: int = 3
    # Input token budget for the drafting prompt (§8.3). Articles and newsletters use twice the slot budgets.
    generation_input_target_tokens: int = 16_000
    generation_input_ceiling_tokens: int = 24_000
    generation_exemplars: int = 3
    generation_resource_passages: int = 10
    generation_knowledge_items: int = 8
    generation_research_claims: int = 12

    # --- Writing Critic and refinement (Phase 7) ---
    # Share of text outside the anchored sentences a refinement may change before its edits are rejected.
    refine_untouched_change_max: float = 0.05
    # The same limit when a planned issue has no anchor (such as overall length).
    refine_unanchored_change_max: float = 0.25
    # Learning proposals need a pattern in at least this many edited drafts, and in this share of recent edits.
    learning_min_occurrences: int = 3
    learning_min_share: float = 0.6
    learning_window: int = 10

    # --- account data rights (Phase 8; NFR-9) ---
    # A finished export stays downloadable for this many days, then the file is deleted.
    export_retention_days: int = 7
    # Original uploaded files are added to an export until their total reaches this size; the rest are listed.
    export_max_original_bytes: int = 500 * 1024 * 1024
    export_max_per_day: int = 3

    # --- fetcher (URL imports) ---
    fetch_user_agent: str = "WritingIntelligenceBot/0.1 (+https://example.invalid/bot)"
    fetch_connect_timeout_seconds: float = 5.0
    fetch_total_timeout_seconds: float = 20.0
    fetch_max_bytes: int = 10 * 1024 * 1024
    fetch_max_redirects: int = 5
    fetch_allowed_ports: Annotated[list[int], NoDecode] = Field(default_factory=lambda: [80, 443])
    fetch_respect_robots: bool = True

    @field_validator("fetch_allowed_ports", mode="before")
    @classmethod
    def _split_ports(cls, value: object) -> object:
        if isinstance(value, str):
            return [int(v) for v in value.split(",") if v.strip()]
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def _asyncpg_driver(cls, value: object) -> object:
        # Managed providers hand out postgres:// or postgresql:// URLs; the application always uses asyncpg.
        if isinstance(value, str):
            for prefix in ("postgres://", "postgresql://"):
                if value.startswith(prefix):
                    return "postgresql+asyncpg://" + value[len(prefix) :]
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    @property
    def is_production_like(self) -> bool:
        return self.app_env in (AppEnv.STAGING, AppEnv.PRODUCTION)

    @property
    def broker_url(self) -> str:
        return self.celery_broker_url or self.redis_url

    @model_validator(mode="after")
    def _validate_production_safety(self) -> Settings:
        if self.is_production_like:
            problems: list[str] = []
            secret = self.jwt_secret.get_secret_value()
            if secret.startswith("dev-only") or len(secret) < 32:
                problems.append("JWT_SECRET must be a random value of at least 32 characters")
            if not self.cookie_secure:
                problems.append("COOKIE_SECURE must be true")
            if self.email_backend is not EmailBackend.SMTP:
                problems.append("EMAIL_BACKEND must be smtp")
            if self.storage_backend is not StorageBackend.S3:
                problems.append("STORAGE_BACKEND must be s3")
            if any(o == "*" for o in self.cors_origins):
                problems.append("CORS_ORIGINS must not contain a wildcard")
            if self.metrics_token is not None and len(self.metrics_token.get_secret_value()) < 32:
                problems.append("METRICS_TOKEN must be a random value of at least 32 characters")
            if problems:
                raise ValueError("Unsafe configuration: " + "; ".join(problems))
        if self.email_backend is EmailBackend.MEMORY and self.app_env is not AppEnv.TEST:
            raise ValueError("EMAIL_BACKEND=memory is only allowed when APP_ENV=test")
        return self


def require_assertions() -> None:
    """Refuse to run with `python -O`, which strips `assert` statements that the code relies on as invariants."""
    if not __debug__:
        raise RuntimeError("Run without -O / PYTHONOPTIMIZE: assertions are part of the application's checks")


@lru_cache
def get_settings() -> Settings:
    require_assertions()
    return Settings()
