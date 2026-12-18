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
from opentelemetry.trace import SpanKind
from sqlalchemy import select

from backend.app.core import db
from backend.app.core.kafka import make_consumer, make_producer
from backend.app.core.logging import post_id_var
from backend.app.core.metrics import KAFKA_CONSUMER_LAG, PUBLISH_DLQ, PUBLISH_LATENCY
from backend.app.core.redis import get_redis
from backend.app.core.settings import get_settings
from backend.app.core.telemetry import (
    attach_context,
    detach_context,
    extract_kafka_context,
    get_tracer,
    inject_kafka_headers,
)
from backend.app.events.messages import (
    PublishDeadLettered,
    PublishResult,
    Topics,
    UnreadableMessage,
    parse,
)
from backend.app.models import Post
from backend.app.pipeline.live import notify_post_changed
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
            ctx = extract_kafka_context(message.headers)
            token = attach_context(ctx)
            tracer = get_tracer("smms.results")
            post_token = post_id_var.set(None)
            try:
                with tracer.start_as_current_span("results.apply", kind=SpanKind.CONSUMER) as span:
                    try:
                        result = parse(PublishResult, message.value)
                    except UnreadableMessage as e:
                        logger.warning("dead-lettering an unreadable result: %s", e)
                        PUBLISH_DLQ.labels("unreadable_result").inc()
                        notice = PublishDeadLettered(reason="unreadable result", detail=str(e))
                        await producer.send_and_wait(
                            topics.dlq,
                            notice.to_bytes(),
                            b"none",
                            headers=inject_kafka_headers(),
                        )
                    else:
                        post_id_var.set(str(result.post_id))
                        span.set_attribute("smms.post_id", str(result.post_id))
                        span.set_attribute("smms.outcome", result.outcome)
                        async with db.get_session_factory()() as session:
                            applied = await apply_result(session, result)
                            post_row = (
                                await session.execute(
                                    select(Post.status, Post.scheduled_at, Post.published_at).where(
                                        Post.id == result.post_id
                                    )
                                )
                            ).first()
                            await session.commit()
                        if applied and post_row is not None:  # after commit: the truth is saved
                            status, scheduled_at, published_at = post_row
                            if status == "published" and published_at is not None:
                                ref = scheduled_at or published_at
                                latency = max(0.0, (published_at - ref).total_seconds())
                                PUBLISH_LATENCY.labels("all").observe(latency)
                            await notify_post_changed(
                                get_redis(), result.workspace_id, result.post_id, status
                            )
                        state_label = "applied" if applied else "ignored (duplicate or stale)"
                        logger.info(
                            "%s %s (attempt %d) %s",
                            result.idempotency_key,
                            result.outcome,
                            result.attempt_no,
                            state_label,
                        )
                    await consumer.commit({partition: message.offset + 1})
                    hw = consumer.highwater(partition)
                    if hw is not None:
                        KAFKA_CONSUMER_LAG.labels(
                            message.topic,
                            f"{settings.topic_prefix}-results",
                            str(message.partition),
                        ).set(max(0, hw - (message.offset + 1)))
            except Exception:
                logger.exception("failed to apply %s@%d; will retry", message.topic, message.offset)
                consumer.seek(partition, message.offset)
                await sleep_or_stop(stop, 1.0)
            finally:
                post_id_var.reset(post_token)
                detach_context(token)
    finally:
        await consumer.stop()
        await producer.stop()
        logger.info("result consumer stopped")


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
