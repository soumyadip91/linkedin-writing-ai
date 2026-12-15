"""Anthropic (Claude) text generation adapter."""

from __future__ import annotations

import time
from typing import Any

import anthropic

from app.ai.types import (
    AIConfigurationError,
    AIRateLimited,
    AIRefusal,
    AIRequestRejected,
    AITruncated,
    AIUnavailable,
    GenerationRequest,
    GenerationResult,
    Usage,
)

SERVER_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str | None, max_retries: int = 2):
        if not api_key:
            raise AIConfigurationError("ANTHROPIC_API_KEY is not configured.")
        self._client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=max_retries)

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        cfg = request.config
        params: dict[str, Any] = {
            "model": cfg.model,
            "max_tokens": cfg.max_tokens,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.system:
            params["system"] = request.system
        output_config: dict[str, Any] = {}
        if cfg.effort:
            output_config["effort"] = cfg.effort
        if request.json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": request.json_schema}
        if output_config:
            params["output_config"] = output_config
        if request.cache_prefix:
            params["cache_control"] = {"type": "ephemeral"}

        started = time.perf_counter()
        client = self._client.with_options(timeout=cfg.timeout_s)
        try:
            if cfg.server_fallback:
                # Policy refusals on the primary model are re-run on a fallback model inside the same call.
                response = await client.beta.messages.create(
                    **params, betas=[SERVER_FALLBACK_BETA], fallbacks="default"
                )
            else:
                response = await client.messages.create(**params)
        except anthropic.RateLimitError as exc:
            raise AIRateLimited("The AI provider is rate limiting requests.") from exc
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            raise AIConfigurationError("The AI provider rejected the configured credentials.") from exc
        except anthropic.BadRequestError as exc:
            raise AIRequestRejected("The AI provider rejected the request.") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise AIUnavailable("The AI provider is temporarily unavailable.") from exc
            raise AIRequestRejected("The AI provider rejected the request.") from exc
        except (anthropic.APIConnectionError, anthropic.APITimeoutError) as exc:
            raise AIUnavailable("Could not reach the AI provider.") from exc

        latency_ms = int((time.perf_counter() - started) * 1000)
        request_id = getattr(response, "_request_id", None)
        if response.stop_reason == "refusal":
            raise AIRefusal("The model declined this request.", provider_request_id=request_id)
        if response.stop_reason == "max_tokens":
            raise AITruncated("The response was cut off before completion.", provider_request_id=request_id)

        text = "".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        u = response.usage
        usage = Usage(
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        served_by_fallback = response.model != cfg.model
        return GenerationResult(
            text=text,
            model=response.model,
            usage=usage,
            latency_ms=latency_ms,
            stop_reason=response.stop_reason,
            provider_request_id=request_id,
            served_by_fallback=served_by_fallback,
        )
