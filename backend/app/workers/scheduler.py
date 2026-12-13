"""The scheduler: finds work whose time has come and puts it into the pipeline.

    uv run python -m backend.app.workers.scheduler

Every few seconds, in one transaction per pass, it queues (1) scheduled posts that are
due, (2) targets whose retry or rate-limit wait is over, and (3) targets left in
`publishing` by a worker that died. Several schedulers can run at once safely.
"""

from __future__ import annotations

import asyncio
import logging

from backend.app.core import db
from backend.app.core.settings import get_settings
from backend.app.pipeline.queueing import run_scheduler_pass
from backend.app.workers.common import run_worker, sleep_or_stop

logger = logging.getLogger("smms.scheduler")


async def run(stop: asyncio.Event) -> None:
    interval = get_settings().scheduler_interval_seconds
    logger.info("scheduler started (every %.1fs)", interval)
    while not stop.is_set():
        try:
            async with db.get_session_factory()() as session:
                counts = await run_scheduler_pass(session)
                await session.commit()
            if any(counts.values()):
                logger.info("queued %s", counts)
        except Exception:  # keep going: the next pass retries
            logger.exception("scheduler pass failed")
        await sleep_or_stop(stop, interval)
    logger.info("scheduler stopped")


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
