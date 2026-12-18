"""Unit tests for configuration safety, log redaction, ids, job backoff, pricing and AI task registry."""

from __future__ import annotations

import time
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.ai.metering import cost_usd, worst_case_cost
from app.ai.registry import load_task_configs, register_text_provider, task_config
from app.ai.types import AIConfigurationError, Usage
from app.core.config import Settings
from app.core.ids import uuid7
from app.core.logging import redact_processor
from app.workers.runner import backoff_seconds


def test_production_settings_reject_unsafe_defaults() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="production", _env_file=None)  # dev JWT secret, insecure cookies, memory email...


def test_production_settings_accept_safe_values() -> None:
    s = Settings(
        app_env="production",
        jwt_secret="x" * 48,
        cookie_secure=True,
        email_backend="smtp",
        smtp_host="smtp.example.com",
        storage_backend="s3",
        s3_bucket="writing-ai-prod",
        cors_origins="https://app.example.com",
        frontend_url="https://app.example.com",
        _env_file=None,
    )
    assert s.is_production_like
    assert s.cors_origins == ["https://app.example.com"]


def test_memory_email_backend_only_in_tests() -> None:
    with pytest.raises(ValidationError):
        Settings(app_env="development", email_backend="memory", _env_file=None)


def test_redaction_removes_secrets_recursively() -> None:
    event = {
        "event": "x",
        "password": "hunter2",
        "nested": {"refresh_token": "abc", "safe": 1, "authorization": "Bearer y"},
        "items": [{"api_key": "k"}],
    }
    out = redact_processor(None, "info", event)
    assert out["password"] == "[REDACTED]"
    assert out["nested"]["refresh_token"] == "[REDACTED]"
    assert out["nested"]["authorization"] == "[REDACTED]"
    assert out["nested"]["safe"] == 1
    assert out["items"][0]["api_key"] == "[REDACTED]"


def test_uuid7_is_time_ordered() -> None:
    first = uuid7()
    time.sleep(0.002)
    second = uuid7()
    assert first.version == 7
    assert first < second


def test_backoff_is_exponential_and_capped() -> None:
    assert [backoff_seconds(n) for n in (1, 2, 3, 4)] == [30, 60, 120, 240]
    assert backoff_seconds(20) == 1800


def test_cost_calculation_uses_price_table() -> None:
    usage = Usage(input_tokens=1_000_000, output_tokens=1_000_000, cache_read_tokens=0, cache_write_tokens=0)
    assert cost_usd("claude-opus-5-5", usage) == Decimal("24")
    assert cost_usd("claude-haiku-5-5", Usage(input_tokens=2_000_000)) == Decimal("0.2")
    assert worst_case_cost("claude-sonnet-5-5", 100_000, 10_000) == Decimal("0.3")


def test_unknown_model_cost_is_refused() -> None:
    with pytest.raises(AIConfigurationError):
        cost_usd("not-a-model", Usage(input_tokens=1))


def test_task_registry_resolves_models_from_settings() -> None:
    configs = load_task_configs()
    assert {"draft", "critique", "classify_intent"} <= set(configs)
    assert task_config("draft").model == "claude-opus-5-5"
    assert task_config("critique").model == "claude-sonnet-5-5"
    assert task_config("classify_intent").model == "claude-haiku-5-5"
    assert task_config("draft").server_fallback is True
    with pytest.raises(AIConfigurationError):
        task_config("no_such_task")


def test_custom_providers_refused_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.ai import registry

    prod = Settings(
        app_env="production",
        jwt_secret="x" * 48,
        cookie_secure=True,
        email_backend="smtp",
        smtp_host="smtp.example.com",
        storage_backend="s3",
        s3_bucket="writing-ai-prod",
        cors_origins="https://app.example.com",
        _env_file=None,
    )
    monkeypatch.setattr(registry, "get_settings", lambda: prod)

    class Fake:
        name = "anthropic"

    with pytest.raises(AIConfigurationError):
        register_text_provider(Fake())  # type: ignore[arg-type]
