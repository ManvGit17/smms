"""Fixtures for the pipeline tests: the real database (shared, rolled back) and a real
Redis (database 15, emptied around each test). Kafka itself is replaced by a list: the
tests call the worker and result functions with the exact bytes the relay would send."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio
import redis.asyncio as aioredis

from backend.app.adapters.fake import FakeAdapter, FakePlatform
from backend.app.core import db
from backend.app.core.redis import TokenBucket
from backend.app.events.messages import PublishDeadLettered, PublishResult
from backend.app.models import OutboxMessage
from backend.app.pipeline.results import apply_result
from backend.app.pipeline.worker import process_request
from backend.app.services import account_service, post_service

REDIS_TEST_URL = "redis://127.0.0.1:6379/15"


@pytest_asyncio.fixture
async def redis_client() -> AsyncIterator[aioredis.Redis]:
    client = aioredis.from_url(REDIS_TEST_URL, decode_responses=True)
    try:
        await client.flushdb()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Redis is not running ({e}); start it with `docker compose up -d --wait`")
    yield client
    await client.flushdb()
    await client.aclose()


class Harness:
    def __init__(self, session: Any, client: aioredis.Redis, person: Any) -> None:
        self.session = session
        self.person = person
        self.client = client
        self.platform = FakePlatform(client)
        self.adapter = FakeAdapter(self.platform)
        self.bucket = TokenBucket(client, capacity=100, refill_per_second=100)
        self.dead_letters: list[PublishDeadLettered] = []

    async def account(self, account_id: str, platform: str = "Facebook") -> Any:
        return await account_service.connect_account(
            self.session, self.person.workspace_id, self.person.user_id, platform, account_id, "x"
        )

    async def post(self, *accounts: Any, content: str = "Hello") -> Any:
        draft = await post_service.create_draft(
            self.session, self.person.workspace_id, self.person.user_id, "T", content,
            [a.id for a in accounts],
        )  # fmt: skip
        return draft

    async def publish(self, post: Any) -> Any:
        return await post_service.publish_post(
            self.session, self.person.workspace_id, self.person.user_id, post.id
        )

    async def unsent(self) -> list[OutboxMessage]:
        from sqlalchemy import select

        return list(
            (
                await self.session.scalars(
                    select(OutboxMessage)
                    .where(OutboxMessage.sent_at.is_(None))
                    .order_by(OutboxMessage.id)
                )
            ).all()
        )

    async def deliver(self, row: OutboxMessage) -> PublishResult | PublishDeadLettered | None:
        """What the relay + a publisher worker do with one requested message."""
        row.sent_at = row.sent_at or dt.datetime.now(dt.UTC)
        await self.session.flush()
        return await process_request(
            db.get_session_factory(), self.adapter, self.bucket, json.dumps(row.payload).encode()
        )

    async def run_all(self, topic_suffix: str = "requested") -> list[PublishResult]:
        """Deliver every unsent `requested` message, apply the results; returns them."""
        results: list[PublishResult] = []
        for row in await self.unsent():
            if not row.topic.endswith(topic_suffix):
                row.sent_at = row.sent_at or dt.datetime.now(dt.UTC)
                if row.topic.endswith("dlq"):
                    self.dead_letters.append(PublishDeadLettered(**row.payload))
                continue
            out = await self.deliver(row)
            if isinstance(out, PublishResult):
                results.append(out)
                await apply_result(self.session, out)
            elif isinstance(out, PublishDeadLettered):
                self.dead_letters.append(out)
        await self.session.flush()
        return results


@pytest_asyncio.fixture
async def harness(
    db_session: Any, redis_client: aioredis.Redis, make_user: Callable[..., Any]
) -> Harness:
    return Harness(db_session, redis_client, await make_user())
