"""AI metering and the Anthropic adapter, without network calls.

The Anthropic SDK client is replaced by a stub at the adapter boundary, so these tests check our
request construction and response/error mapping, not the provider. Live provider calls are covered by
tests marked `live`, which run only when ANTHROPIC_API_KEY is set and are excluded by default.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.ai import registry
from app.ai.metering import CallScope, generate_metered
from app.ai.providers.anthropic_provider import SERVER_FALLBACK_BETA, AnthropicProvider
from app.ai.types import (
    AIBudgetExceeded,
    AIRateLimited,
    AIRefusal,
    AITruncated,
    AIUnavailable,
    GenerationRequest,
    GenerationResult,
    Message,
    Usage,
)
from app.core.db import get_sessionmaker, system_session
from app.models import AiUsage


@dataclass
class FakeProvider:
    name: str = "anthropic"
    error: Exception | None = None
    calls: list[GenerationRequest] = field(default_factory=list)

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.calls.append(request)
        if self.error:
            raise self.error
        return GenerationResult(
            text="ok",
            model=request.config.model,
            usage=Usage(input_tokens=1000, output_tokens=500),
            latency_ms=12,
            stop_reason="end_turn",
            provider_request_id="req_1",
        )


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    fake = FakeProvider()
    monkeypatch.setattr(registry, "_providers", {})
    registry.register_text_provider(fake)
    return fake


@pytest.fixture
async def scope(make_account) -> CallScope:  # type: ignore[no-untyped-def]
    account = await make_account(f"meter-{uuid.uuid4().hex[:8]}@example.com")
    return CallScope(workspace_id=account.workspace_id, user_id=account.user_id, step_key="test")


async def _usage_rows() -> list[AiUsage]:
    async with system_session() as s:
        return list(await s.scalars(select(AiUsage)))


async def test_successful_call_is_metered(provider: FakeProvider, scope: CallScope) -> None:
    async with system_session() as s:
        result = await generate_metered(s, scope, "critique", [Message("user", "hello")])
    assert result.text == "ok"
    rows = await _usage_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row.model == "claude-sonnet-5-5" and row.outcome == "ok" and row.task == "critique"
    # 1000 in * $2/M + 500 out * $10/M = 0.002 + 0.005
    assert row.cost_usd == Decimal("0.007")
    assert row.price_table_version == "2026-12-15"


async def test_failed_call_is_metered_even_if_caller_rolls_back(provider: FakeProvider, scope: CallScope) -> None:
    provider.error = AIRateLimited("slow down")
    maker = get_sessionmaker()
    async with maker() as s:
        await s.begin()
        with pytest.raises(AIRateLimited):
            await generate_metered(s, scope, "draft", [Message("user", "hello")])
        await s.rollback()
    rows = await _usage_rows()
    assert [(r.outcome, r.error_code, r.cost_usd) for r in rows] == [("error", "ai_rate_limited", Decimal(0))]


async def test_cost_ceiling_blocks_before_calling_provider(
    provider: FakeProvider, scope: CallScope, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "ai_request_cost_ceiling_usd", 0.01)
    async with system_session() as s:
        with pytest.raises(AIBudgetExceeded):
            await generate_metered(s, scope, "draft", [Message("user", "x" * 300_000)])
    assert provider.calls == []


# ---------------------------------------------------------------- Anthropic adapter (stubbed SDK client)


class _Block:
    def __init__(self, text: str) -> None:
        self.type = "text"
        self.text = text


class _Resp:
    def __init__(self, stop_reason: str, model: str = "claude-opus-5-5") -> None:
        self.stop_reason = stop_reason
        self.model = model
        self.content = [_Block("Hello"), _Block(" world")]
        self.usage = type(
            "U",
            (),
            {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 3, "cache_creation_input_tokens": 0},
        )()
        self._request_id = "req_abc"


class _Messages:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Client:
    def __init__(self, outcome: Any) -> None:
        self.messages = _Messages(outcome)
        self.beta = type("B", (), {"messages": _Messages(outcome)})()

    def with_options(self, **_: Any) -> _Client:
        return self


def _adapter(outcome: Any) -> tuple[AnthropicProvider, _Client]:
    provider = AnthropicProvider("test-key")
    client = _Client(outcome)
    provider._client = client  # type: ignore[assignment]
    return provider, client


def _request(task: str) -> GenerationRequest:
    return GenerationRequest(config=registry.task_config(task), messages=[Message("user", "hi")], system="sys")


async def test_adapter_builds_request_with_fallback_and_effort() -> None:
    provider, client = _adapter(_Resp("end_turn"))
    result = await provider.generate(_request("draft"))
    sent = client.beta.messages.kwargs
    assert sent["model"] == "claude-opus-5-5"
    assert sent["betas"] == [SERVER_FALLBACK_BETA] and sent["fallbacks"] == "default"
    assert sent["output_config"] == {"effort": "medium"}
    assert sent["system"] == "sys" and sent["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in sent and "temperature" not in sent
    assert result.text == "Hello world" and result.usage.cache_read_tokens == 3
    assert result.provider_request_id == "req_abc" and not result.served_by_fallback


async def test_adapter_sends_structured_output_schema_with_effort() -> None:
    provider, client = _adapter(_Resp("end_turn", model="claude-haiku-5-5"))
    schema = {
        "type": "object",
        "properties": {"a": {"type": "string"}},
        "required": ["a"],
        "additionalProperties": False,
    }
    request = GenerationRequest(
        config=registry.task_config("dna_sample_analysis"), messages=[Message("user", "hi")], json_schema=schema
    )
    await provider.generate(request)
    assert client.messages.kwargs["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": schema},
    }


async def test_adapter_uses_plain_endpoint_without_fallback() -> None:
    provider, client = _adapter(_Resp("end_turn", model="claude-haiku-5-5"))
    await provider.generate(_request("classify_intent"))
    assert client.messages.kwargs["model"] == "claude-haiku-5-5"
    assert "betas" not in client.messages.kwargs


async def test_adapter_reports_fallback_model() -> None:
    provider, _ = _adapter(_Resp("end_turn", model="claude-opus-4-8"))
    assert (await provider.generate(_request("draft"))).served_by_fallback is True


@pytest.mark.parametrize(("stop_reason", "error"), [("refusal", AIRefusal), ("max_tokens", AITruncated)])
async def test_adapter_never_returns_refusals_or_truncation_as_success(stop_reason: str, error: type) -> None:
    provider, _ = _adapter(_Resp(stop_reason))
    with pytest.raises(error):
        await provider.generate(_request("draft"))


async def test_adapter_maps_sdk_errors() -> None:
    import anthropic

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    rate_limited = anthropic.RateLimitError("rate", response=httpx.Response(429, request=request), body=None)
    server_error = anthropic.InternalServerError("boom", response=httpx.Response(500, request=request), body=None)
    for exc, expected in ((rate_limited, AIRateLimited), (server_error, AIUnavailable)):
        provider, _ = _adapter(exc)
        with pytest.raises(expected):
            await provider.generate(_request("classify_intent"))


@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY not set")
async def test_live_anthropic_call() -> None:
    provider = AnthropicProvider(os.environ["ANTHROPIC_API_KEY"])
    result = await provider.generate(
        GenerationRequest(
            config=registry.task_config("classify_intent"),
            messages=[Message("user", "Reply with the single word: ready")],
        )
    )
    assert result.text.strip()
