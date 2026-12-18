"""Run the whole pipeline in one process, for local development and demos.

    uv run python -m backend.app.workers.dev

Starts the scheduler, the outbox relay, one publisher and the result consumer as tasks of
a single process, which uses far less memory than four. In production each runs as its
own process (see the other modules in this package). If the publisher "crashes" (the fake
platform's `fake-crash-*` accounts do this on purpose) it is restarted, as a process
supervisor would do.
"""

from __future__ import annotations

import asyncio
import logging

from backend.app.adapters.fake import SimulatedWorkerCrash
from backend.app.workers import (
    collector,
    metrics_consumer,
    publisher,
    refresher,
    relay,
    results,
    scheduler,
)
from backend.app.workers.common import run_worker

logger = logging.getLogger("smms.dev")


async def supervised_publisher(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await publisher.run(stop)
        except SimulatedWorkerCrash:
            logger.warning("publisher crashed (simulated); restarting")


async def run(stop: asyncio.Event) -> None:
    await asyncio.gather(
        scheduler.run(stop),
        relay.run(stop),
        supervised_publisher(stop),
        results.run(stop),
        collector.run(stop),
        metrics_consumer.run(stop),
        refresher.run(stop),
    )


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
