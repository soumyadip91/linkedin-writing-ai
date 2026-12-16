"""Cost calculation and per-call usage records for every AI call."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Any, Literal

import yaml
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.registry import BACKEND_ROOT, embedding_provider, task_config, text_provider
from app.ai.types import (
    AIBudgetExceeded,
    AIConfigurationError,
    AIError,
    GenerationRequest,
    GenerationResult,
    Message,
    StreamSink,
    Usage,
)
from app.core.config import get_settings
from app.core.db import set_system_context
from app.models import AiUsage

MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class Prices:
    input: Decimal
    output: Decimal
    cache_read: Decimal
    cache_write: Decimal


@lru_cache
def _price_table() -> tuple[str, dict[str, Prices]]:
    raw: dict[str, Any] = yaml.safe_load((BACKEND_ROOT / get_settings().ai_pricing_file).read_text())
    models = {
        name: Prices(
            input=Decimal(str(p["input"])),
            output=Decimal(str(p["output"])),
            cache_read=Decimal(str(p.get("cache_read", p["input"]))),
            cache_write=Decimal(str(p.get("cache_write_5m", p["input"]))),
        )
        for name, p in raw["models"].items()
    }
    return str(raw["version"]), models


def price_table_version() -> str:
    return _price_table()[0]


def cost_usd(model: str, usage: Usage) -> Decimal:
    prices = _price_table()[1].get(model)
    if prices is None:
        raise AIConfigurationError(f"No price configured for model {model!r}; add it to config/pricing.yaml")
    total = (
        Decimal(usage.input_tokens) * prices.input
        + Decimal(usage.output_tokens) * prices.output
        + Decimal(usage.cache_read_tokens) * prices.cache_read
        + Decimal(usage.cache_write_tokens) * prices.cache_write
    ) / MILLION
    return total.quantize(Decimal("0.000001"))


def worst_case_cost(model: str, estimated_input_tokens: int, max_output_tokens: int) -> Decimal:
    return cost_usd(
        model,
        Usage(input_tokens=estimated_input_tokens, output_tokens=max_output_tokens),
    )


@dataclass(frozen=True)
class CallScope:
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None
    job_id: uuid.UUID | None = None
    step_key: str | None = None


async def generate_metered(
    session: AsyncSession,
    scope: CallScope,
    task: str,
    messages: list[Message],
    *,
    system: str | None = None,
    estimated_input_tokens: int | None = None,
    json_schema: dict[str, Any] | None = None,
    stream: StreamSink | None = None,
) -> GenerationResult:
    """Run a generation task with a budget precheck, and record usage and cost whatever the outcome."""
    cfg = task_config(task)
    estimate = estimated_input_tokens or sum(len(m.content) for m in messages) // 3 + len(system or "") // 3
    ceiling = Decimal(str(get_settings().ai_request_cost_ceiling_usd))
    if worst_case_cost(cfg.model, estimate, cfg.max_tokens) > ceiling:
        raise AIBudgetExceeded("This request exceeds the per-request cost ceiling.")

    provider = text_provider(cfg.provider)
    try:
        result = await provider.generate(
            GenerationRequest(config=cfg, messages=messages, system=system, json_schema=json_schema, stream=stream)
        )
    except AIError as exc:
        # Recorded in its own transaction so the record survives the caller's rollback.
        async with (
            async_sessionmaker(session.bind)() as usage_session,
            usage_session.begin(),
        ):
            await set_system_context(usage_session)
            usage_session.add(
                AiUsage(
                    workspace_id=scope.workspace_id,
                    user_id=scope.user_id,
                    job_id=scope.job_id,
                    step_key=scope.step_key,
                    task=task,
                    provider=cfg.provider,
                    model=cfg.model,
                    cost_usd=Decimal(0),
                    price_table_version=price_table_version(),
                    outcome="error",
                    error_code=exc.code,
                    provider_request_id=exc.provider_request_id,
                )
            )
        raise
    session.add(
        AiUsage(
            workspace_id=scope.workspace_id,
            user_id=scope.user_id,
            job_id=scope.job_id,
            step_key=scope.step_key,
            task=task,
            provider=cfg.provider,
            model=result.model,
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            cache_read_tokens=result.usage.cache_read_tokens,
            cache_write_tokens=result.usage.cache_write_tokens,
            cost_usd=cost_usd(result.model, result.usage),
            price_table_version=price_table_version(),
            latency_ms=result.latency_ms,
            outcome="fallback" if result.served_by_fallback else "ok",
            provider_request_id=result.provider_request_id,
        )
    )
    return result


async def embed_metered(
    session: AsyncSession,
    scope: CallScope,
    texts: list[str],
    input_type: Literal["document", "query"],
    *,
    task: str = "embed",
) -> list[list[float]]:
    """Embed texts and record token usage and cost (errors recorded in their own transaction)."""
    provider = embedding_provider()
    started = time.perf_counter()
    try:
        vectors = await provider.embed(texts, input_type)
    except AIError as exc:
        async with async_sessionmaker(session.bind)() as usage_session, usage_session.begin():
            await set_system_context(usage_session)
            usage_session.add(
                AiUsage(
                    workspace_id=scope.workspace_id,
                    user_id=scope.user_id,
                    job_id=scope.job_id,
                    step_key=scope.step_key,
                    task=task,
                    provider=provider.name,
                    model=provider.model_id,
                    cost_usd=Decimal(0),
                    price_table_version=price_table_version(),
                    outcome="error",
                    error_code=exc.code,
                )
            )
        raise
    tokens = provider.last_usage_tokens
    session.add(
        AiUsage(
            workspace_id=scope.workspace_id,
            user_id=scope.user_id,
            job_id=scope.job_id,
            step_key=scope.step_key,
            task=task,
            provider=provider.name,
            model=provider.model_id,
            input_tokens=tokens,
            output_tokens=0,
            cost_usd=cost_usd(provider.model_id, Usage(input_tokens=tokens)),
            price_table_version=price_table_version(),
            latency_ms=int((time.perf_counter() - started) * 1000),
            outcome="ok",
        )
    )
    return vectors
