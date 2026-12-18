"""The metrics collector: fetches analytics from platforms for published posts.

    uv run python -m backend.app.workers.collector

Runs on a timer. For each recently published post_target it asks the platform adapter
for the current numbers and produces a `MetricSnapshot` to `smms.analytics.metrics`.

Quota budget and priority:
  - Publishing always has first call on the quota: any account with active
    `queued`/`publishing`/`waiting` targets (or an empty publishing token bucket)
    is skipped for metrics collection during that pass.
  - Polling slows as a post ages:
      • published < 24 h  → poll every 1 h
      • 24 h – 7 d        → poll every 6 h
      • 7 d – max_age     → poll every 24 h
      • > max_age (30 d)  → stop collecting
  - Per (platform, account) hourly budget (`SMMS_ANALYTICS_QUOTA_PER_HOUR`): when the
    budget is short, the newest posts go first (`ORDER BY published_at DESC`).
  - Batch endpoints (`BatchMetricsAdapter.fetch_metrics_batch`) are used when available.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import uuid
from collections import defaultdict
from typing import Protocol

import redis.asyncio as aioredis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from backend.app.adapters import registry
from backend.app.adapters.base import BatchMetricsAdapter
from backend.app.core import db
from backend.app.core.kafka import make_producer
from backend.app.core.redis import SlidingWindow, get_redis
from backend.app.core.settings import get_settings
from backend.app.events.messages import MetricSnapshot, Topics
from backend.app.models import Post, PostMetricSnapshot, PostTarget, SocialAccount
from backend.app.workers.common import client_id, run_worker, sleep_or_stop

logger = logging.getLogger("smms.collector")

# (max_age, min_polling_interval) — evaluated from youngest to oldest.
_BUCKETS = [
    (dt.timedelta(hours=24), dt.timedelta(hours=1)),
    (dt.timedelta(days=7), dt.timedelta(hours=6)),
]


class ProducerLike(Protocol):
    async def send_and_wait(self, topic: str, value: bytes, key: bytes) -> object: ...


def min_interval_for_age(age: dt.timedelta, max_age_days: int = 30) -> dt.timedelta | None:
    """Return the minimum interval between polls for a post of this age, or None to stop."""
    if age >= dt.timedelta(days=max_age_days):
        return None
    for threshold, interval in _BUCKETS:
        if age < threshold:
            return interval
    return dt.timedelta(hours=24)


async def _publishing_busy_accounts(session: AsyncSession) -> set[uuid.UUID]:
    """Accounts currently engaged in publishing so metrics never steal their quota."""
    stmt = (
        select(PostTarget.social_account_id)
        .where(PostTarget.status.in_(("queued", "publishing", "waiting")))
        .distinct()
    )
    return set((await session.scalars(stmt)).all())


async def _publish_bucket_low(
    redis_client: aioredis.Redis, platform: str, account_id: uuid.UUID
) -> bool:
    """True when the account's publishing token bucket is nearly empty (< 1 token)."""
    raw = await redis_client.hget(f"smms:bucket:{platform}:{account_id}", "tokens")
    if raw is None:
        return False
    try:
        return float(raw) < 1.0
    except ValueError:
        return False


async def collect_once(
    factory: async_sessionmaker[AsyncSession],
    producer: ProducerLike,
    topics: Topics,
    redis_client: aioredis.Redis,
    *,
    now: dt.datetime | None = None,
) -> dict[str, int]:
    """Run one metrics collection pass. Returns counts of collected and skipped targets."""
    settings = get_settings()
    now = now or dt.datetime.now(dt.UTC)
    cutoff = now - dt.timedelta(days=settings.metrics_max_age_days)

    async with factory() as session:
        busy_accounts = await _publishing_busy_accounts(session)
        stmt = (
            select(PostTarget)
            .join(Post, Post.id == PostTarget.post_id)
            .join(SocialAccount, SocialAccount.id == PostTarget.social_account_id)
            .where(
                PostTarget.status == "published",
                PostTarget.platform_post_id.is_not(None),
                Post.published_at >= cutoff,
            )
            .options(
                selectinload(PostTarget.post),
                selectinload(PostTarget.social_account).selectinload(SocialAccount.oauth_token),
            )
            .order_by(Post.published_at.desc(), PostTarget.id.desc())
            .limit(200)
        )
        targets = list((await session.scalars(stmt)).all())

        ppids = [t.platform_post_id for t in targets if t.platform_post_id]
        last_snap_map: dict[str, dt.datetime] = {}
        if ppids:
            sub = (
                select(
                    PostMetricSnapshot.platform_post_id,
                    func.max(PostMetricSnapshot.collected_at).label("last_at"),
                )
                .where(PostMetricSnapshot.platform_post_id.in_(ppids))
                .group_by(PostMetricSnapshot.platform_post_id)
            )
            for row in (await session.execute(sub)).all():
                last_snap_map[row.platform_post_id] = row.last_at

    counts = {"collected": 0, "skipped_fresh": 0, "skipped_priority": 0, "skipped_quota": 0}
    window = SlidingWindow(redis_client)

    # Group due targets by (platform, social_account_id) while preserving newest-first order.
    grouped: dict[tuple[str, uuid.UUID], list[PostTarget]] = defaultdict(list)
    for target in targets:
        ppid = target.platform_post_id
        post = target.post
        if not ppid or not post or not post.published_at:
            continue

        min_interval = min_interval_for_age(now - post.published_at, settings.metrics_max_age_days)
        if min_interval is None:
            continue

        last_at = last_snap_map.get(ppid)
        if last_at and (now - last_at) < min_interval:
            counts["skipped_fresh"] += 1
            continue

        acct_id = target.social_account_id
        platform = target.social_account.platform if target.social_account else "fake"
        if acct_id in busy_accounts or await _publish_bucket_low(redis_client, platform, acct_id):
            counts["skipped_priority"] += 1
            continue

        allowed, _ = await window.hit(
            f"analytics:{platform}:{acct_id}", settings.analytics_quota_per_hour, 3600
        )
        if not allowed:
            counts["skipped_quota"] += 1
            continue

        grouped[(platform, acct_id)].append(target)

    for (platform, _acct_id), acct_targets in grouped.items():
        first_account = acct_targets[0].social_account
        adapter = (
            registry.get_adapter_for_account(first_account)
            if first_account is not None
            else registry.get_adapter(platform)
        )
        ppid_list = [t.platform_post_id for t in acct_targets if t.platform_post_id]
        metrics_map: dict[str, dict[str, int]] = {}
        if isinstance(adapter, BatchMetricsAdapter):
            try:
                metrics_map = await adapter.fetch_metrics_batch(ppid_list)
            except Exception as e:
                logger.warning("fetch_metrics_batch failed for %s: %s", platform, e)
                continue
        else:
            for ppid in ppid_list:
                try:
                    metrics_map[ppid] = await adapter.fetch_metrics(ppid)
                except Exception as e:
                    logger.warning("fetch_metrics failed for %s: %s", ppid, e)

        for ppid, metrics in metrics_map.items():
            event = MetricSnapshot(
                platform_post_id=ppid,
                collected_at=now,
                metrics=metrics,
            )
            await producer.send_and_wait(topics.metrics, event.to_bytes(), ppid.encode())
            counts["collected"] += 1

    return counts


async def run(stop: asyncio.Event) -> None:
    interval = get_settings().metrics_collector_interval_seconds
    topics = Topics.from_settings()
    producer = make_producer(client_id("collector"))
    await producer.start()
    logger.info("metrics collector started (every %.1fs)", interval)
    try:
        while not stop.is_set():
            try:
                counts = await collect_once(db.get_session_factory(), producer, topics, get_redis())
                if any(counts.values()):
                    logger.info("metrics pass: %s", counts)
            except Exception:
                logger.exception("metrics collection pass failed")
            await sleep_or_stop(stop, interval)
    finally:
        await producer.stop()
        logger.info("metrics collector stopped")


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
