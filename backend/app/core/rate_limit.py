"""Fixed-window rate limiting backed by Redis.

Fixed windows are simple and adequate for abuse protection; limits are deliberately generous for
normal use. When Redis is unavailable we fail open for reads of ordinary endpoints but log loudly;
authentication endpoints fail closed.
"""

from __future__ import annotations

import ipaddress
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Request
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.errors import ServiceUnavailable, TooManyRequests
from app.core.logging import get_logger
from app.core.redis import get_redis

log = get_logger(__name__)


@dataclass(frozen=True)
class Limit:
    name: str
    max_requests: int
    window_seconds: int
    fail_closed: bool = False


def client_ip(request: Request) -> str:
    """The address rate limits are keyed on.

    Each trusted proxy appends the address it received the request from to X-Forwarded-For, so with N trusted
    proxies the client is the N-th entry from the right. Entries further left were sent by the client and are
    ignored: taking the left-most entry would let anyone choose their own rate-limit bucket.
    """
    peer = request.client.host if request.client else "unknown"
    hops = get_settings().trusted_proxy_hops
    forwarded = request.headers.get("x-forwarded-for")
    if hops == 0 or not forwarded:
        return peer
    entries = [entry.strip() for entry in forwarded.split(",") if entry.strip()]
    # A shorter chain than configured means every entry came from a trusted proxy: the left-most is the client.
    candidate = entries[-hops] if len(entries) >= hops else entries[0]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        log.warning("forwarded_for_unparseable", hops=hops, entries=len(entries))
        return peer


async def hit(limit: Limit, key: str) -> None:
    if not get_settings().rate_limit_enabled:
        return
    window = int(time.time()) // limit.window_seconds
    redis_key = f"rl:{limit.name}:{key}:{window}"
    try:
        redis = get_redis()
        async with redis.pipeline(transaction=True) as pipe:
            pipe.incr(redis_key)
            pipe.expire(redis_key, limit.window_seconds + 1)
            count, _ = await pipe.execute()
    except RedisError as exc:
        log.error("rate_limit_backend_unavailable", limit=limit.name, error_type=type(exc).__name__)
        if limit.fail_closed:
            raise ServiceUnavailable("Temporarily unavailable. Try again shortly.") from exc
        return
    if int(count) > limit.max_requests:
        retry_after = limit.window_seconds - int(time.time()) % limit.window_seconds
        raise TooManyRequests(retry_after=max(retry_after, 1))


def by_ip(limit: Limit) -> Callable[[Request], Awaitable[None]]:
    async def dependency(request: Request) -> None:
        await hit(limit, client_ip(request))

    return dependency


LOGIN_PER_IP = Limit("login_ip", 10, 60, fail_closed=True)
LOGIN_PER_IP_HOURLY = Limit("login_ip_h", 100, 3600, fail_closed=True)
REGISTER_PER_IP = Limit("register_ip", 5, 3600, fail_closed=True)
PASSWORD_RESET_PER_IP = Limit("reset_ip", 5, 900, fail_closed=True)
REFRESH_PER_IP = Limit("refresh_ip", 60, 60)
GENERAL_PER_USER = Limit("general_user", 300, 60)
