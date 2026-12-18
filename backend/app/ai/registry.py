"""Task-based model registry: maps a task name to provider, model and parameters from config."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.ai.providers.base import EmbeddingProvider, TextGenerationProvider
from app.ai.types import AIConfigurationError, TaskConfig
from app.core.config import Settings, get_settings

_PLACEHOLDER = re.compile(r"\$\{([A-Z0-9_]+)\}")
BACKEND_ROOT = Path(__file__).resolve().parents[2]


def _resolve(value: str, settings: Settings) -> str:
    def sub(match: re.Match[str]) -> str:
        attr = match.group(1).lower()
        if not hasattr(settings, attr):
            raise AIConfigurationError(f"Unknown setting {match.group(1)} in AI task configuration")
        return str(getattr(settings, attr))

    return _PLACEHOLDER.sub(sub, value)


@lru_cache
def load_task_configs() -> dict[str, TaskConfig]:
    settings = get_settings()
    raw: dict[str, Any] = yaml.safe_load((BACKEND_ROOT / settings.ai_tasks_file).read_text())
    configs: dict[str, TaskConfig] = {}
    for name, spec in raw.get("tasks", {}).items():
        configs[name] = TaskConfig(
            task=name,
            provider=spec["provider"],
            model=_resolve(str(spec["model"]), settings),
            max_tokens=int(spec["max_tokens"]),
            timeout_s=float(spec.get("timeout_s", 120)),
            effort=spec.get("effort"),
            server_fallback=bool(spec.get("server_fallback", False)),
        )
    return configs


def task_config(task: str) -> TaskConfig:
    try:
        return load_task_configs()[task]
    except KeyError as exc:
        raise AIConfigurationError(f"No AI task named {task!r}") from exc


_providers: dict[str, TextGenerationProvider] = {}


def register_text_provider(provider: TextGenerationProvider) -> None:
    """Used by tests to register a test double. Production refuses non-real providers (see below)."""
    if get_settings().is_production_like:
        raise AIConfigurationError("Registering custom providers is not allowed in staging or production.")
    _providers[provider.name] = provider


def text_provider(name: str) -> TextGenerationProvider:
    if name in _providers:
        return _providers[name]
    settings = get_settings()
    if name == "anthropic":
        from app.ai.providers.anthropic_provider import AnthropicProvider

        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        provider = AnthropicProvider(key)
        _providers[name] = provider
        return provider
    raise AIConfigurationError(f"Unknown AI provider {name!r}")


_embedding_provider: EmbeddingProvider | None = None


def register_embedding_provider(provider: EmbeddingProvider | None) -> None:
    """Used by tests to install a deterministic test double. Refused in staging and production."""
    global _embedding_provider
    if get_settings().is_production_like:
        raise AIConfigurationError("Registering custom providers is not allowed in staging or production.")
    _embedding_provider = provider


def embedding_provider() -> EmbeddingProvider:
    global _embedding_provider
    if _embedding_provider is not None:
        return _embedding_provider
    settings = get_settings()
    from app.ai.providers.voyage_provider import VoyageProvider

    key = settings.voyage_api_key.get_secret_value() if settings.voyage_api_key else None
    if not key:
        raise AIConfigurationError("Embeddings are not configured: set VOYAGE_API_KEY.")
    _embedding_provider = VoyageProvider(
        key,
        model_id=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
        rerank_model=settings.rerank_model,
        base_url=settings.voyage_base_url,
    )
    return _embedding_provider


def embeddings_configured() -> bool:
    key = get_settings().voyage_api_key
    return _embedding_provider is not None or bool(key and key.get_secret_value())


def ai_configuration_status() -> list[str]:
    """Human-readable list of AI features unavailable because configuration is missing."""
    settings = get_settings()
    missing: list[str] = []
    providers = {cfg.provider for cfg in load_task_configs().values()}
    if "anthropic" in providers and not settings.anthropic_api_key:
        missing.append("text generation: ANTHROPIC_API_KEY not set")
    if not embeddings_configured():
        missing.append("semantic search and resource indexing: VOYAGE_API_KEY not set")
    return missing
