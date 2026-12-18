"""The metrics consumer: writes PostMetricSnapshot rows from smms.analytics.metrics.

    uv run python -m backend.app.workers.metrics_consumer

Consumes `smms.analytics.metrics` and upserts one row per (platform_post_id,
collected_at minute) plus updates `post_metrics_daily`. Idempotent: a re-delivered
message updates the same snapshot row rather than duplicating it.
"""

from __future__ import annotations

import asyncio
import logging

from aiokafka.structs import TopicPartition
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import db
from backend.app.core.kafka import make_consumer
from backend.app.core.settings import get_settings
from backend.app.events.messages import MetricSnapshot, Topics, UnreadableMessage, parse
from backend.app.repositories.analytics import upsert_snapshot
from backend.app.workers.common import client_id, run_worker, sleep_or_stop

logger = logging.getLogger("smms.metrics_consumer")


async def apply_metric_message(session: AsyncSession, raw: bytes | None) -> bool:
    """Parse and persist one Kafka metric snapshot message. Returns False if unreadable."""
    try:
        event = parse(MetricSnapshot, raw)
    except UnreadableMessage as e:
        logger.warning("unreadable metrics message, skipping: %s", e)
        return False
    await upsert_snapshot(
        session,
        event.platform_post_id,
        event.metrics,
        event.collected_at,
    )
    return True


async def run(stop: asyncio.Event) -> None:
    settings, topics = get_settings(), Topics.from_settings()
    consumer = make_consumer(
        topics.metrics, f"{settings.topic_prefix}-metrics", client_id("metrics")
    )
    await consumer.start()
    logger.info("metrics consumer started")
    try:
        while not stop.is_set():
            try:
                message = await asyncio.wait_for(consumer.getone(), timeout=1.0)
            except TimeoutError:
                continue
            partition = TopicPartition(message.topic, message.partition)
            try:
                async with db.get_session_factory()() as session:
                    applied = await apply_metric_message(session, message.value)
                    await session.commit()
                if applied:
                    logger.debug("snapshot saved from offset %d", message.offset)
                await consumer.commit({partition: message.offset + 1})
            except Exception:
                logger.exception("failed to apply metrics@%d; will retry", message.offset)
                consumer.seek(partition, message.offset)
                await sleep_or_stop(stop, 1.0)
    finally:
        await consumer.stop()
        logger.info("metrics consumer stopped")


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
