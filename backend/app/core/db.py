"""Async database engine and the per-request session.

One engine (with a connection pool) per process, created on first use so importing the
app never touches the database. Tables are created only by Alembic.

`get_session` is the FastAPI dependency every route uses. The request's work is
committed when the route finishes without raising, and rolled back if anything is raised
(typed errors included), so a failed request changes nothing.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.core.settings import get_settings

logger = logging.getLogger(__name__)

AfterCommit = Callable[[], Awaitable[None]]

_engine: AsyncEngine | None = None
_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            get_settings().database_url(),
            pool_size=5,
            max_overflow=5,
            pool_pre_ping=True,  # drop connections the server has closed
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _factory
    if _factory is None:
        _factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _factory


def set_session_factory(factory: async_sessionmaker[AsyncSession] | None) -> None:
    """Replace the factory. Tests use this to run inside a rolled-back transaction."""
    global _factory
    _factory = factory


async def dispose_engine() -> None:
    global _engine, _factory
    if _engine is not None:
        await _engine.dispose()
    _engine = _factory = None


def after_commit(session: AsyncSession, callback: AfterCommit) -> None:
    """Run `callback` once this session's transaction has committed (never on rollback).
    Used for work that must not happen unless the database change sticks, such as
    deleting a stored file."""
    session.info.setdefault("after_commit", []).append(callback)


async def run_after_commit(session: AsyncSession) -> None:
    for callback in session.info.pop("after_commit", []):
        try:
            await callback()
        except Exception:  # a leftover file is harmless; failing the request is not
            logger.exception("after-commit callback failed")


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_session_factory()() as session:
        try:
            yield session
            await session.commit()
        except BaseException:
            await session.rollback()
            raise
        await run_after_commit(session)
