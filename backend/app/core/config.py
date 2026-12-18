"""Centralised, environment-driven configuration.

All settings come from environment variables (optionally a local `.env` file that is never
committed). Startup validation fails fast on unsafe production configuration.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class EmailBackend(StrEnum):
    SMTP = "smtp"
    MEMORY = "memory"  # test only: keeps messages in process memory


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- application ---
    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "Writing Intelligence"
    frontend_url: str = "http://localhost:3000"
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])
    log_level: str = "INFO"
    log_json: bool = True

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

    # --- jobs ---
    job_outbox_stale_seconds: int = 60
    job_heartbeat_stale_seconds: int = 300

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
            if any(o == "*" for o in self.cors_origins):
                problems.append("CORS_ORIGINS must not contain a wildcard")
            if problems:
                raise ValueError("Unsafe configuration: " + "; ".join(problems))
        if self.email_backend is EmailBackend.MEMORY and self.app_env is not AppEnv.TEST:
            raise ValueError("EMAIL_BACKEND=memory is only allowed when APP_ENV=test")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
