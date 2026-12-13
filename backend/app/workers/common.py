"""Shared plumbing for the worker processes: logging, graceful shutdown, the loop."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from collections.abc import Awaitable, Callable

from backend.app.core import db
from backend.app.core.redis import close_redis
from backend.app.loop import selector_loop_factory

Runner = Callable[[asyncio.Event], Awaitable[None]]


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )


def client_id(role: str) -> str:
    return f"smms-{role}-{os.getpid()}"


async def sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    """Sleep, but wake up at once if asked to stop."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


def run_worker(runner: Runner) -> None:
    """Run `runner` until Ctrl+C or a termination signal, then shut down cleanly.

    The selector loop is used on every platform because psycopg's async mode needs it on
    Windows (see backend/app/loop.py)."""
    configure_logging()

    async def main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        def request_stop(*_: object) -> None:
            loop.call_soon_threadsafe(stop.set)

        for name in ("SIGINT", "SIGTERM", "SIGBREAK"):  # SIGBREAK exists only on Windows
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), request_stop)
        try:
            await runner(stop)
        finally:
            await db.dispose_engine()
            await close_redis()

    asyncio.run(main(), loop_factory=selector_loop_factory)
