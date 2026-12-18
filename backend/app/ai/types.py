"""Provider-neutral request/response types and errors for AI capabilities."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Role = Literal["user", "assistant"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True)
class TaskConfig:
    task: str
    provider: str
    model: str
    max_tokens: int
    timeout_s: float
    effort: Effort | None = None
    server_fallback: bool = False


class StreamSink(Protocol):
    """Receives text as it is generated. `reset` discards everything sent so far: the provider moved to a
    fallback model mid-stream and the primary model's partial text is not part of the answer."""

    async def text(self, delta: str) -> None: ...

    async def reset(self) -> None: ...


@dataclass(frozen=True)
class GenerationRequest:
    config: TaskConfig
    messages: list[Message]
    system: str | None = None
    cache_prefix: bool = True
    # JSON Schema for structured output. Callers still validate the result: constrained decoding is not
    # available on every deployment (for example CMEK organisations) and a fallback model may answer.
    json_schema: dict[str, Any] | None = None
    # When set, the provider streams the answer and passes text to the sink as it arrives. The result is the same
    # as a non-streamed call: complete text, usage and stop reason.
    stream: StreamSink | None = None


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True)
class GenerationResult:
    text: str
    model: str
    usage: Usage
    latency_ms: int
    stop_reason: str | None
    provider_request_id: str | None = None
    served_by_fallback: bool = False
    raw_metadata: dict[str, str] = field(default_factory=dict)


class AIError(Exception):
    code = "ai_error"
    retryable = False

    def __init__(self, message: str, *, provider_request_id: str | None = None):
        super().__init__(message)
        self.provider_request_id = provider_request_id


class AIConfigurationError(AIError):
    code = "ai_not_configured"


class AIRateLimited(AIError):
    code = "ai_rate_limited"
    retryable = True


class AIUnavailable(AIError):
    code = "ai_unavailable"
    retryable = True


class AIRequestRejected(AIError):
    code = "ai_request_rejected"


class AIRefusal(AIError):
    code = "ai_refusal"


class AITruncated(AIError):
    """Output hit max_tokens: never treated as a successful, complete answer."""

    code = "ai_truncated"


class AIBudgetExceeded(AIError):
    code = "ai_budget_exceeded"
