"""The outbox relay: copies outbox rows to Kafka, then marks them sent.

This is what guarantees a message is never lost between the database and Kafka: the row
was committed together with the state change, and it stays unsent until Kafka has
confirmed it. If the relay dies after sending but before marking, the message is sent
again later. That is the at-least-once guarantee, and every consumer tolerates it.

Only one relay is active at a time: it holds a Postgres advisory lock for the length of
its transaction, and any other relay finds the lock taken and does nothing. One sender
means messages for one account keep the order they were written in.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any, Protocol

from opentelemetry.trace import SpanKind
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.metrics import OUTBOX_RELAYED
from backend.app.core.telemetry import (
    attach_context,
    detach_context,
    extract_kafka_context,
    get_tracer,
    inject_kafka_headers,
)
from backend.app.models import OutboxMessage

logger = logging.getLogger(__name__)

RELAY_LOCK_ID = 7_101_001  # an arbitrary number that names "the outbox relay"


class Sender(Protocol):
    async def send_and_wait(self, topic: str, value: bytes, key: bytes) -> object: ...


async def _send_with_headers(
    producer: Sender,
    topic: str,
    value: bytes,
    key: bytes,
    headers: list[tuple[str, bytes]],
) -> None:
    try:
        await producer.send_and_wait(topic, value, key, headers=headers)  # type: ignore[call-arg]
    except TypeError:
        await producer.send_and_wait(topic, value, key)


async def relay_once(session: AsyncSession, producer: Sender, batch_size: int = 100) -> int:
    """Send up to `batch_size` unsent rows, oldest first, and commit them as sent.
    Returns how many were sent (0 when idle, or when another relay is the active one)."""
    got_lock = (
        await session.execute(text("select pg_try_advisory_xact_lock(:id)"), {"id": RELAY_LOCK_ID})
    ).scalar_one()
    if not got_lock:
        await session.rollback()
        return 0
    rows = (
        await session.scalars(
            select(OutboxMessage)
            .where(OutboxMessage.sent_at.is_(None))
            .order_by(OutboxMessage.id)  # uuidv7 ids sort by creation time
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
    ).all()
    sent = 0
    tracer = get_tracer("smms.relay")
    for row in rows:
        payload: dict[str, Any] = dict(row.payload)
        trace_dict = payload.pop("_trace", None)
        raw_headers: list[tuple[str, bytes | None]] = (
            [(str(k), str(v).encode("utf-8")) for k, v in trace_dict.items()]
            if isinstance(trace_dict, dict)
            else []
        )
        ctx = extract_kafka_context(raw_headers)
        token = attach_context(ctx)
        try:
            with tracer.start_as_current_span("outbox.relay", kind=SpanKind.PRODUCER) as span:
                span.set_attribute("messaging.destination.name", row.topic)
                span.set_attribute("messaging.kafka.message.key", row.key)
                headers = inject_kafka_headers()
                await _send_with_headers(
                    producer, row.topic, json.dumps(payload).encode(), row.key.encode(), headers
                )
        finally:
            detach_context(token)
        OUTBOX_RELAYED.labels(row.topic).inc()
        row.sent_at = dt.datetime.now(dt.UTC)
        sent += 1
    await session.commit()  # also releases the advisory lock
    return sent
