"""Kafka producers, consumers and topic creation (aiokafka)."""

from __future__ import annotations

import logging

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError

from backend.app.core.settings import get_settings

logger = logging.getLogger(__name__)


def make_producer(client_id: str) -> AIOKafkaProducer:
    """An idempotent producer: the broker discards duplicates caused by the producer's
    own retries, and every send waits for all in-sync replicas (`acks=all`)."""
    return AIOKafkaProducer(
        bootstrap_servers=get_settings().kafka_bootstrap,
        client_id=client_id,
        enable_idempotence=True,
        acks="all",
        linger_ms=5,
    )


def make_consumer(topic: str, group_id: str, client_id: str) -> AIOKafkaConsumer:
    """A consumer that never commits by itself. The code commits an offset only after the
    work for that message is finished, so a crash makes the message come back rather than
    disappear."""
    return AIOKafkaConsumer(
        topic,
        bootstrap_servers=get_settings().kafka_bootstrap,
        group_id=group_id,
        client_id=client_id,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
        session_timeout_ms=15_000,
        heartbeat_interval_ms=3_000,
    )


async def create_topics(partitions: dict[str, int]) -> dict[str, str]:
    """Create each topic with an explicit partition count. Existing topics are left alone.
    Returns {topic: "created" | "exists"}."""
    admin = AIOKafkaAdminClient(bootstrap_servers=get_settings().kafka_bootstrap)
    await admin.start()
    result: dict[str, str] = {}
    try:
        for name, count in partitions.items():
            try:
                await admin.create_topics(
                    [NewTopic(name=name, num_partitions=count, replication_factor=1)]
                )
                result[name] = "created"
            except TopicAlreadyExistsError:
                result[name] = "exists"
    finally:
        await admin.close()
    return result
