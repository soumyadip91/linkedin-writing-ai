"""Registry of job handlers by job type."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class JobError(Exception):
    """A non-retryable failure with a user-safe message."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class RetryableJobError(JobError):
    """A transient failure (provider outage, network). Retried with backoff up to max_attempts."""


class JobCancelled(Exception):
    pass


@dataclass
class JobContext:
    job_id: uuid.UUID
    job_type: str
    workspace_id: uuid.UUID | None
    user_id: uuid.UUID | None
    payload: dict[str, Any]
    attempt: int
    sessionmaker: async_sessionmaker[AsyncSession]
    report: Callable[[int, str | None, str | None], Awaitable[None]]
    is_cancel_requested: Callable[[], Awaitable[bool]]

    async def progress(self, pct: int, step: str | None = None, message: str | None = None) -> None:
        await self.report(max(0, min(100, pct)), step, message)
        if await self.is_cancel_requested():
            raise JobCancelled()


Handler = Callable[[JobContext], Awaitable[dict[str, Any] | None]]


@dataclass(frozen=True)
class HandlerSpec:
    handler: Handler
    queue: str
    timeout_seconds: int


_HANDLERS: dict[str, HandlerSpec] = {}


def job_handler(job_type: str, *, queue: str, timeout_seconds: int = 600) -> Callable[[Handler], Handler]:
    def decorator(fn: Handler) -> Handler:
        _HANDLERS[job_type] = HandlerSpec(fn, queue, timeout_seconds)
        return fn

    return decorator


def get_handler(job_type: str) -> HandlerSpec | None:
    return _HANDLERS.get(job_type)


def registered_types() -> list[str]:
    return sorted(_HANDLERS)
