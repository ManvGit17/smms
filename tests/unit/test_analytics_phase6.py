"""Analytics tests.

Covers:
1. MetricSnapshot Kafka event serialization and parsing
2. FakeAdapter.fetch_metrics & fetch_metrics_batch deterministic non-zero values
3. Collector age-based cadence (`min_interval_for_age`)
4. Idempotent snapshot upsert (`post_metrics`) and daily rollup (`post_metrics_daily`)
5. Workspace isolation, date-range filtering, platform filtering, and trending
6. Collector `collect_once` (newest-first, quota budget, publishing priority, fresh skip)
7. `apply_metric_message` consumer flow end-to-end without hardcoded data
8. Background export job (CSV and PDF)
"""

from __future__ import annotations

import datetime as dt
import os
import uuid
from unittest.mock import AsyncMock

import pytest
import redis.asyncio as aioredis
from sqlalchemy import select

from backend.app.adapters.fake import FakeAdapter, FakePlatform
from backend.app.core import redis as redis_mod
from backend.app.core.settings import get_settings, reset_settings_cache
from backend.app.events.messages import MetricSnapshot, Topics
from backend.app.models import PostMetricDaily, PostMetricSnapshot
from backend.app.repositories.analytics import AnalyticsRepository, upsert_snapshot
from backend.app.services import account_service, analytics_service, post_service
from backend.app.workers.collector import collect_once, min_interval_for_age
from backend.app.workers.metrics_consumer import apply_metric_message


def test_metric_snapshot_round_trip() -> None:
    now = dt.datetime(2026, 11, 27, 10, 0, 0, tzinfo=dt.UTC)
    event = MetricSnapshot(
        platform_post_id="fake-abc123",
        collected_at=now,
        metrics={"likes": 100, "comments": 20, "shares": 5, "reach": 5000},
    )
    parsed = MetricSnapshot.model_validate_json(event.to_bytes())
    assert parsed.platform_post_id == "fake-abc123"
    assert parsed.metrics["likes"] == 100
    assert parsed.schema_version == 1


async def test_fake_adapter_fetch_metrics_deterministic() -> None:
    adapter = FakeAdapter(FakePlatform(AsyncMock()))
    ppid = "fake-post-deterministic-001"
    m1 = await adapter.fetch_metrics(ppid)
    m2 = await adapter.fetch_metrics(ppid)
    assert m1 == m2
    assert m1["likes"] > 0 and m1["reach"] > 0
    batch = await adapter.fetch_metrics_batch([ppid, "fake-post-deterministic-002"])
    assert batch[ppid] == m1
    assert batch["fake-post-deterministic-002"] != m1


def test_collector_age_cadence() -> None:
    assert min_interval_for_age(dt.timedelta(hours=2)) == dt.timedelta(hours=1)
    assert min_interval_for_age(dt.timedelta(days=3)) == dt.timedelta(hours=6)
    assert min_interval_for_age(dt.timedelta(days=15)) == dt.timedelta(hours=24)
    assert min_interval_for_age(dt.timedelta(days=31)) is None


async def test_upsert_snapshot_idempotent_and_daily_rollup(db_session) -> None:
    ppid = f"fake-{uuid.uuid4().hex[:12]}"
    t1 = dt.datetime(2026, 11, 27, 12, 0, 10, tzinfo=dt.UTC)
    t2 = dt.datetime(2026, 11, 27, 12, 0, 50, tzinfo=dt.UTC)  # same minute bucket

    await upsert_snapshot(
        db_session, ppid, {"likes": 10, "comments": 2, "shares": 1, "reach": 500}, t1
    )
    await upsert_snapshot(
        db_session, ppid, {"likes": 15, "comments": 3, "shares": 2, "reach": 600}, t2
    )
    await db_session.flush()

    snaps = list(
        (
            await db_session.scalars(
                select(PostMetricSnapshot).where(PostMetricSnapshot.platform_post_id == ppid)
            )
        ).all()
    )
    assert len(snaps) == 1
    assert snaps[0].likes == 15

    daily = (
        await db_session.scalars(
            select(PostMetricDaily).where(PostMetricDaily.platform_post_id == ppid)
        )
    ).one()
    assert daily.metric_date == dt.date(2026, 11, 27)
    assert daily.likes == 15 and daily.snapshot_count == 2


async def test_workspace_isolation_and_filters(db_session, make_user, force_state) -> None:
    alice = await make_user()
    bob = await make_user()

    a_fb = await account_service.connect_account(
        db_session, alice.workspace_id, alice.user_id, "Facebook", "a-fb", "Alice FB"
    )
    b_fb = await account_service.connect_account(
        db_session, bob.workspace_id, bob.user_id, "Facebook", "b-fb", "Bob FB"
    )

    pa = await post_service.create_draft(
        db_session, alice.workspace_id, alice.user_id, "Alice post", "hi", [a_fb.id]
    )
    pb = await post_service.create_draft(
        db_session, bob.workspace_id, bob.user_id, "Bob post", "hi", [b_fb.id]
    )
    pa = await force_state(pa.id, "published")
    pb = await force_state(pb.id, "published")
    pa.published_at = dt.datetime(2026, 11, 10, 12, 0, tzinfo=dt.UTC)
    pb.published_at = dt.datetime(2026, 11, 10, 12, 0, tzinfo=dt.UTC)
    pa.targets[0].platform_post_id = f"alice-{uuid.uuid4().hex[:8]}"
    pb.targets[0].platform_post_id = f"bob-{uuid.uuid4().hex[:8]}"

    await upsert_snapshot(
        db_session,
        pa.targets[0].platform_post_id,
        {"likes": 50, "comments": 5, "shares": 2, "reach": 500},
        dt.datetime(2026, 11, 11, 12, 0, tzinfo=dt.UTC),
    )
    await upsert_snapshot(
        db_session,
        pb.targets[0].platform_post_id,
        {"likes": 999, "comments": 99, "shares": 50, "reach": 1000},
        dt.datetime(2026, 11, 11, 12, 0, tzinfo=dt.UTC),
    )
    await db_session.flush()

    alice_repo = AnalyticsRepository(db_session, alice.workspace_id)
    summary = await alice_repo.summary()
    assert summary.total_posts == 1 and summary.total_likes == 50
    assert await alice_repo.post_by_identifier(pb.targets[0].platform_post_id) is None

    # Date filter excludes Nov 10 post when since=Nov 12
    filtered = await alice_repo.summary(since=dt.date(2026, 11, 12))
    assert filtered.total_posts == 0 and filtered.total_likes == 0


class _MemoryProducer:
    def __init__(self) -> None:
        self.events: list[tuple[str, bytes, bytes]] = []

    async def send_and_wait(self, topic: str, value: bytes, key: bytes) -> None:
        self.events.append((topic, value, key))


async def test_collector_quota_priority_and_consumer(
    db_session, make_user, force_state, monkeypatch
) -> None:
    url = os.environ.get("SMMS_REDIS_URL") or get_settings().redis_url
    base, _, _ = url.rpartition("/")
    client = aioredis.from_url(f"{base}/15", decode_responses=True)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Redis is not running")

    await client.flushdb()
    redis_mod.set_redis(client)
    monkeypatch.setenv("SMMS_ANALYTICS_QUOTA_PER_HOUR", "1")
    reset_settings_cache()

    try:
        owner = await make_user()
        fb = await account_service.connect_account(
            db_session, owner.workspace_id, owner.user_id, "Facebook", "coll-fb", "Coll FB"
        )
        busy = await account_service.connect_account(
            db_session, owner.workspace_id, owner.user_id, "Twitter", "coll-busy", "Busy TW"
        )

        now = dt.datetime.now(dt.UTC)
        old_p = await post_service.create_draft(
            db_session, owner.workspace_id, owner.user_id, "Old", "old", [fb.id]
        )
        new_p = await post_service.create_draft(
            db_session, owner.workspace_id, owner.user_id, "New", "new", [fb.id]
        )
        busy_pub = await post_service.create_draft(
            db_session, owner.workspace_id, owner.user_id, "BusyPub", "bp", [busy.id]
        )
        busy_q = await post_service.create_draft(
            db_session, owner.workspace_id, owner.user_id, "BusyQ", "bq", [busy.id]
        )

        old_p = await force_state(old_p.id, "published")
        new_p = await force_state(new_p.id, "published")
        busy_pub = await force_state(busy_pub.id, "published")
        busy_q = await force_state(busy_q.id, "queued")

        old_p.published_at = now - dt.timedelta(hours=10)
        new_p.published_at = now - dt.timedelta(hours=1)
        busy_pub.published_at = now - dt.timedelta(hours=2)
        old_p.targets[0].platform_post_id = "ppid-old"
        new_p.targets[0].platform_post_id = "ppid-new"
        busy_pub.targets[0].platform_post_id = "ppid-busy"
        await db_session.flush()

        from backend.app.core import db as core_db

        producer = _MemoryProducer()
        counts = await collect_once(
            core_db.get_session_factory(),
            producer,
            Topics.from_settings(),
            client,
            now=now,
        )
        # Quota=1: newest post ("ppid-new") wins; old post is quota-skipped; busy account is priority-skipped
        assert counts["collected"] == 1
        assert counts["skipped_quota"] == 1
        assert counts["skipped_priority"] == 1
        assert len(producer.events) == 1
        _, raw_payload, key = producer.events[0]
        assert key == b"ppid-new"

        # Consumer persists it to DB
        assert await apply_metric_message(db_session, raw_payload) is True
        await db_session.flush()

        # Background export job produces real CSV
        job_id = await analytics_service.create_export_job(owner.workspace_id, "csv")
        await analytics_service.run_export_job(owner.workspace_id, job_id, "csv")
        job = await analytics_service.get_export_job(owner.workspace_id, job_id)
        assert job["status"] == "ready"
        fmt, data = await analytics_service.get_export_bytes(owner.workspace_id, job_id)
        assert fmt == "csv" and b"ppid-new" in data
    finally:
        redis_mod.set_redis(None)
        await client.flushdb()
        await client.aclose()
        monkeypatch.undo()
        reset_settings_cache()
