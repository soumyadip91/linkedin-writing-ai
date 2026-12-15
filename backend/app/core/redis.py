"""Redis clients, one per event loop.

redis.asyncio connections are bound to the event loop that created them. The API runs a single
loop, but Celery tasks run each job in a fresh loop, so clients are cached per loop.
"""

from __future__ import annotations

import asyncio
import weakref

from redis.asyncio import Redis

from app.core.config import get_settings

_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Redis] = weakref.WeakKeyDictionary()


def get_redis() -> Redis:
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None:
        client = Redis.from_url(get_settings().redis_url, decode_responses=True)
        _clients[loop] = client
    return client
