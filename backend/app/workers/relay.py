"""The outbox relay: copies outbox rows to Kafka.

    uv run python -m backend.app.workers.relay

Run one, or more for standby: only the instance holding the advisory lock sends.
"""

from __future__ import annotations

import asyncio
import logging

from backend.app.core import db
from backend.app.core.kafka import make_producer
from backend.app.pipeline.relay import relay_once
from backend.app.workers.common import client_id, run_worker, sleep_or_stop

logger = logging.getLogger("smms.relay")
IDLE_SECONDS = 0.25


async def run(stop: asyncio.Event) -> None:
    producer = make_producer(client_id("relay"))
    await producer.start()
    logger.info("relay started")
    try:
        while not stop.is_set():
            try:
                async with db.get_session_factory()() as session:
                    sent = await relay_once(session, producer)
                if sent:
                    logger.info("sent %d message(s)", sent)
                    continue  # there may be more: go straight round again
            except Exception:
                logger.exception("relay pass failed")
            await sleep_or_stop(stop, IDLE_SECONDS)
    finally:
        await producer.stop()
        logger.info("relay stopped")


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
