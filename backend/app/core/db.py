"""Database engine, sessions and tenant (workspace) context for Row-Level Security.

Every request-scoped transaction sets `app.workspace_id` with `set_config(..., true)` (local to
the transaction). RLS policies compare rows against it. A small number of system code paths
(authentication lookups, job dispatch, maintenance) open an explicit `system_session`, which sets
`app.rls_bypass = on`; these are named, reviewed and audited.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import get_settings


@lru_cache
def get_engine() -> AsyncEngine:
    s = get_settings()
    return create_async_engine(
        s.database_url,
        pool_size=s.database_pool_size,
        max_overflow=s.database_max_overflow,
        pool_pre_ping=True,
    )


def create_worker_engine() -> AsyncEngine:
    """Engines for Celery tasks are created per event loop and must not share pooled connections."""
    return create_async_engine(get_settings().database_url, poolclass=NullPool)


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def set_workspace_context(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    await session.execute(text("SELECT set_config('app.workspace_id', :ws, true)"), {"ws": str(workspace_id)})
    await session.execute(text("SELECT set_config('app.rls_bypass', 'off', true)"))


async def set_system_context(session: AsyncSession) -> None:
    await session.execute(text("SELECT set_config('app.rls_bypass', 'on', true)"))


@asynccontextmanager
async def system_session(
    maker: async_sessionmaker[AsyncSession] | None = None,
) -> AsyncIterator[AsyncSession]:
    """A transaction allowed to cross workspaces. Use only in reviewed system code paths."""
    maker = maker or get_sessionmaker()
    async with maker() as session, session.begin():
        await set_system_context(session)
        yield session


@asynccontextmanager
async def workspace_session(
    workspace_id: uuid.UUID, maker: async_sessionmaker[AsyncSession] | None = None
) -> AsyncIterator[AsyncSession]:
    maker = maker or get_sessionmaker()
    async with maker() as session, session.begin():
        await set_workspace_context(session, workspace_id)
        yield session
