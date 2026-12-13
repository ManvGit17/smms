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
from typing import Protocol

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import OutboxMessage

logger = logging.getLogger(__name__)

RELAY_LOCK_ID = 7_101_001  # an arbitrary number that names "the outbox relay"


class Sender(Protocol):
    async def send_and_wait(self, topic: str, value: bytes, key: bytes) -> object: ...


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
    for row in rows:
        await producer.send_and_wait(row.topic, json.dumps(row.payload).encode(), row.key.encode())
        row.sent_at = dt.datetime.now(dt.UTC)
        sent += 1
    await session.commit()  # also releases the advisory lock
    return sent
