"""A publisher worker: consumes `publish.requested`, calls the platform, emits a result.

    uv run python -m backend.app.workers.publisher

Run as many as you like: they share one consumer group, so Kafka gives each a share of
the partitions (and keeps one account's messages on one partition, in order). Each
worker handles its messages one at a time; a slow platform call holds up only the
partitions that worker owns.

The offset is committed only after the result event has been produced. If the process
dies before that, Kafka hands the message to another worker; the target's database state
(see pipeline/worker.py) makes that safe.
"""

from __future__ import annotations

import asyncio
import logging
import os

from aiokafka.structs import TopicPartition

from backend.app.adapters.fake import SimulatedWorkerCrash
from backend.app.adapters.registry import get_adapter
from backend.app.core import db
from backend.app.core.kafka import make_consumer, make_producer
from backend.app.core.redis import TokenBucket, get_redis
from backend.app.core.settings import get_settings
from backend.app.events.messages import PublishDeadLettered, Topics
from backend.app.pipeline.worker import process_request
from backend.app.workers.common import client_id, run_worker, sleep_or_stop

logger = logging.getLogger("smms.publisher")
CRASH_EXIT_CODE = 70


async def run(stop: asyncio.Event, hard_exit_on_crash: bool = False) -> None:
    settings, topics = get_settings(), Topics.from_settings()
    consumer = make_consumer(
        topics.requested, f"{settings.topic_prefix}-publisher", client_id("publisher")
    )
    producer = make_producer(client_id("publisher"))
    bucket = TokenBucket(
        get_redis(), settings.rate_bucket_capacity, settings.rate_bucket_refill_per_second
    )
    adapter = get_adapter("")
    await producer.start()
    await consumer.start()
    logger.info("publisher started")
    try:
        while not stop.is_set():
            try:
                message = await asyncio.wait_for(consumer.getone(), timeout=1.0)
            except TimeoutError:
                continue
            partition = TopicPartition(message.topic, message.partition)
            try:
                event = await process_request(
                    db.get_session_factory(), adapter, bucket, message.value
                )
                if event is not None:
                    pid = getattr(event, "post_id", None)
                    topic = topics.dlq if isinstance(event, PublishDeadLettered) else topics.result
                    key = str(pid or "none")
                    await producer.send_and_wait(topic, event.to_bytes(), key.encode())
                # Only now: the work is done and its result is on Kafka.
                await consumer.commit({partition: message.offset + 1})
                logger.info(
                    "handled %s@%d: %s", message.topic, message.offset,
                    type(event).__name__ if event is not None else "nothing to do",
                )  # fmt: skip
            except SimulatedWorkerCrash as crash:
                logger.critical("simulated crash: %s", crash)
                if hard_exit_on_crash:
                    os._exit(CRASH_EXIT_CODE)  # no cleanup, like a killed process
                raise
            except Exception:
                # Do not move past a message that failed: committing a later offset would
                # silently mark this one done. Go back to it and try again.
                logger.exception(
                    "failed to process %s@%d; will retry", message.topic, message.offset
                )
                consumer.seek(partition, message.offset)
                await sleep_or_stop(stop, 1.0)
    finally:
        await consumer.stop()
        await producer.stop()
        logger.info("publisher stopped")


def main() -> None:
    async def runner(stop: asyncio.Event) -> None:
        await run(stop, hard_exit_on_crash=True)

    run_worker(runner)


if __name__ == "__main__":
    main()
