"""Shared plumbing for the worker processes: logging, graceful shutdown, the loop."""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Awaitable, Callable

from backend.app.core import db
from backend.app.core.logging import configure_logging as setup_logging
from backend.app.core.redis import close_redis
from backend.app.core.settings import get_settings
from backend.app.core.telemetry import configure_telemetry
from backend.app.loop import selector_loop_factory
from backend.app.workers.health_server import start_worker_health_server

Runner = Callable[[asyncio.Event], Awaitable[None]]


def configure_logging() -> None:
    setup_logging()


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
        settings = get_settings()
        setup_logging(fmt=settings.log_format)
        configure_telemetry(settings.otel_service_name, console=settings.otel_console)
        health_srv = await start_worker_health_server(settings.worker_health_port)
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
            if health_srv is not None:
                health_srv.close()
                await health_srv.wait_closed()
            await db.dispose_engine()
            await close_redis()

    asyncio.run(main(), loop_factory=selector_loop_factory)
