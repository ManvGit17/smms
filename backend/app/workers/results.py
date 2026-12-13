"""The result consumer: the only process that records publish outcomes in the database.

    uv run python -m backend.app.workers.results

Consumes `publish.result` (keyed by post, so one post's results arrive in order) and
applies each with `pipeline.results.apply_result`, which is idempotent. A result it cannot
read is dead-lettered rather than dropped.
"""

from __future__ import annotations

import asyncio
import logging

from aiokafka.structs import TopicPartition

from backend.app.core import db
from backend.app.core.kafka import make_consumer, make_producer
from backend.app.core.settings import get_settings
from backend.app.events.messages import (
    PublishDeadLettered,
    PublishResult,
    Topics,
    UnreadableMessage,
    parse,
)
from backend.app.pipeline.results import apply_result
from backend.app.workers.common import client_id, run_worker, sleep_or_stop

logger = logging.getLogger("smms.results")


async def run(stop: asyncio.Event) -> None:
    settings, topics = get_settings(), Topics.from_settings()
    consumer = make_consumer(
        topics.result, f"{settings.topic_prefix}-results", client_id("results")
    )
    producer = make_producer(client_id("results"))
    await producer.start()
    await consumer.start()
    logger.info("result consumer started")
    try:
        while not stop.is_set():
            try:
                message = await asyncio.wait_for(consumer.getone(), timeout=1.0)
            except TimeoutError:
                continue
            partition = TopicPartition(message.topic, message.partition)
            try:
                try:
                    result = parse(PublishResult, message.value)
                except UnreadableMessage as e:
                    logger.warning("dead-lettering an unreadable result: %s", e)
                    notice = PublishDeadLettered(reason="unreadable result", detail=str(e))
                    await producer.send_and_wait(topics.dlq, notice.to_bytes(), b"none")
                else:
                    async with db.get_session_factory()() as session:
                        applied = await apply_result(session, result)
                        await session.commit()
                    state_label = "applied" if applied else "ignored (duplicate or stale)"
                    logger.info(
                        "%s %s (attempt %d) %s",
                        result.idempotency_key,
                        result.outcome,
                        result.attempt_no,
                        state_label,
                    )
                await consumer.commit({partition: message.offset + 1})
            except Exception:
                logger.exception("failed to apply %s@%d; will retry", message.topic, message.offset)
                consumer.seek(partition, message.offset)
                await sleep_or_stop(stop, 1.0)
    finally:
        await consumer.stop()
        await producer.stop()
        logger.info("result consumer stopped")


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
