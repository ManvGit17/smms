"""Analytics repository: workspace-scoped queries over real post_metrics.

All workspace analytics queries go through `AnalyticsRepository(session, workspace_id)`
which scopes every target query to `Post.workspace_id == self.workspace_id`.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import (
    Post,
    PostMetricDaily,
    PostMetricSnapshot,
    PostTarget,
    SocialAccount,
)
from backend.app.repositories.scoped import _Scoped


@dataclass(frozen=True)
class MetricRow:
    platform_post_id: str
    platform: str
    post_id: uuid.UUID
    content_summary: str
    published_at: dt.datetime
    likes: int
    comments: int
    shares: int
    reach: int


@dataclass(frozen=True)
class SummaryRow:
    total_likes: int
    total_comments: int
    total_shares: int
    total_reach: int
    total_posts: int


async def latest_snapshots_for_targets(
    session: AsyncSession, platform_post_ids: list[str]
) -> dict[str, PostMetricSnapshot]:
    """Latest snapshot for each platform_post_id."""
    if not platform_post_ids:
        return {}
    sub = (
        select(
            PostMetricSnapshot.platform_post_id,
            func.max(PostMetricSnapshot.collected_at).label("max_at"),
        )
        .where(PostMetricSnapshot.platform_post_id.in_(platform_post_ids))
        .group_by(PostMetricSnapshot.platform_post_id)
        .subquery()
    )
    stmt = select(PostMetricSnapshot).join(
        sub,
        (PostMetricSnapshot.platform_post_id == sub.c.platform_post_id)
        & (PostMetricSnapshot.collected_at == sub.c.max_at),
    )
    rows = list((await session.scalars(stmt)).all())
    return {r.platform_post_id: r for r in rows}


class AnalyticsRepository(_Scoped):
    def _base_targets(self) -> Any:
        return (
            select(PostTarget)
            .join(Post, Post.id == PostTarget.post_id)
            .join(SocialAccount, SocialAccount.id == PostTarget.social_account_id)
            .where(
                Post.workspace_id == self.workspace_id,
                PostTarget.status == "published",
                PostTarget.platform_post_id.is_not(None),
            )
        )

    async def _filtered_targets(
        self,
        platform: str | None = None,
        since: dt.date | None = None,
        until: dt.date | None = None,
    ) -> list[PostTarget]:
        stmt = self._base_targets()
        if platform:
            stmt = stmt.where(SocialAccount.platform == platform)
        if since:
            since_dt = dt.datetime(since.year, since.month, since.day, tzinfo=dt.UTC)
            stmt = stmt.where(Post.published_at >= since_dt)
        if until:
            until_dt = dt.datetime(
                until.year, until.month, until.day, tzinfo=dt.UTC
            ) + dt.timedelta(days=1)
            stmt = stmt.where(Post.published_at < until_dt)
        stmt = stmt.order_by(Post.published_at.desc(), PostTarget.id.desc())
        return list((await self.session.scalars(stmt)).all())

    async def _build_rows(self, targets: list[PostTarget]) -> list[MetricRow]:
        if not targets:
            return []
        ids = [t.platform_post_id for t in targets if t.platform_post_id]
        snaps = await latest_snapshots_for_targets(self.session, ids)

        post_ids = list({t.post_id for t in targets})
        posts_map = {
            p.id: p
            for p in (await self.session.scalars(select(Post).where(Post.id.in_(post_ids)))).all()
        }
        acct_ids = list({t.social_account_id for t in targets})
        accts_map = {
            a.id: a
            for a in (
                await self.session.scalars(
                    select(SocialAccount).where(SocialAccount.id.in_(acct_ids))
                )
            ).all()
        }

        rows: list[MetricRow] = []
        for t in targets:
            ppid = t.platform_post_id
            if not ppid:
                continue
            snap = snaps.get(ppid)
            post = posts_map.get(t.post_id)
            acct = accts_map.get(t.social_account_id)
            published_at = (
                post.published_at
                if post and post.published_at
                else dt.datetime.min.replace(tzinfo=dt.UTC)
            )
            summary_text = (post.title or post.content)[:80] if post else ""
            rows.append(
                MetricRow(
                    platform_post_id=ppid,
                    platform=acct.platform if acct else "Unknown",
                    post_id=t.post_id,
                    content_summary=summary_text,
                    published_at=published_at,
                    likes=snap.likes if snap else 0,
                    comments=snap.comments if snap else 0,
                    shares=snap.shares if snap else 0,
                    reach=snap.reach if snap else 0,
                )
            )
        return rows

    async def summary(
        self,
        platform: str | None = None,
        since: dt.date | None = None,
        until: dt.date | None = None,
    ) -> SummaryRow:
        targets = await self._filtered_targets(platform, since, until)
        if not targets:
            return SummaryRow(
                total_likes=0, total_comments=0, total_shares=0, total_reach=0, total_posts=0
            )
        ids = [t.platform_post_id for t in targets if t.platform_post_id]
        snaps = await latest_snapshots_for_targets(self.session, ids)
        return SummaryRow(
            total_likes=sum(s.likes for s in snaps.values()),
            total_comments=sum(s.comments for s in snaps.values()),
            total_shares=sum(s.shares for s in snaps.values()),
            total_reach=sum(s.reach for s in snaps.values()),
            total_posts=len(targets),
        )

    async def posts(
        self,
        platform: str | None = None,
        since: dt.date | None = None,
        until: dt.date | None = None,
    ) -> list[MetricRow]:
        targets = await self._filtered_targets(platform, since, until)
        return await self._build_rows(targets)

    async def post_by_identifier(self, platform_post_id: str) -> MetricRow | None:
        stmt = self._base_targets().where(PostTarget.platform_post_id == platform_post_id)
        target = (await self.session.scalars(stmt)).first()
        if target is None:
            return None
        rows = await self._build_rows([target])
        return rows[0] if rows else None

    async def daily_history(self, platform_post_id: str, limit: int = 30) -> list[PostMetricDaily]:
        """Daily metric rollups for one post that belongs to this workspace."""
        owned = await self.post_by_identifier(platform_post_id)
        if owned is None:
            return []
        stmt = (
            select(PostMetricDaily)
            .where(PostMetricDaily.platform_post_id == platform_post_id)
            .order_by(PostMetricDaily.metric_date.desc())
            .limit(limit)
        )
        return list((await self.session.scalars(stmt)).all())

    async def trending(
        self,
        days: int = 30,
        limit: int = 5,
        platform: str | None = None,
    ) -> list[MetricRow]:
        since = (dt.datetime.now(dt.UTC) - dt.timedelta(days=days)).date()
        rows = await self.posts(platform=platform, since=since)

        def _score(r: MetricRow) -> tuple[float, int]:
            eng = ((r.likes + r.comments) / r.reach) if r.reach else 0.0
            return (eng, r.likes + r.comments)

        return sorted(rows, key=_score, reverse=True)[:limit]


async def upsert_snapshot(
    session: AsyncSession,
    platform_post_id: str,
    metrics: dict[str, int],
    collected_at: dt.datetime,
) -> None:
    """Write one snapshot to `post_metrics` and maintain `post_metrics_daily`.

    Idempotent on `(platform_post_id, collected_at truncated to minute)`: a re-delivered
    Kafka message updates the snapshot without creating a duplicate.
    """
    bucket = collected_at.astimezone(dt.UTC).replace(second=0, microsecond=0)
    likes = metrics.get("likes", 0)
    comments = metrics.get("comments", 0)
    shares = metrics.get("shares", 0)
    reach = metrics.get("reach", 0)

    snapshot_sql = text(
        """
        INSERT INTO post_metrics
            (id, platform_post_id, collected_at, likes, comments, shares, reach)
        VALUES (uuidv7(), :ppid, :at, :likes, :comments, :shares, :reach)
        ON CONFLICT (platform_post_id, collected_at)
        DO UPDATE SET
            likes    = EXCLUDED.likes,
            comments = EXCLUDED.comments,
            shares   = EXCLUDED.shares,
            reach    = EXCLUDED.reach
        """
    )
    await session.execute(
        snapshot_sql,
        {
            "ppid": platform_post_id,
            "at": bucket,
            "likes": likes,
            "comments": comments,
            "shares": shares,
            "reach": reach,
        },
    )

    daily_sql = text(
        """
        INSERT INTO post_metrics_daily
            (id, platform_post_id, metric_date, likes, comments, shares, reach, snapshot_count)
        VALUES (uuidv7(), :ppid, :metric_date, :likes, :comments, :shares, :reach, 1)
        ON CONFLICT (platform_post_id, metric_date)
        DO UPDATE SET
            likes          = EXCLUDED.likes,
            comments       = EXCLUDED.comments,
            shares         = EXCLUDED.shares,
            reach          = EXCLUDED.reach,
            snapshot_count = post_metrics_daily.snapshot_count + 1,
            updated_at     = now()
        """
    )
    await session.execute(
        daily_sql,
        {
            "ppid": platform_post_id,
            "metric_date": bucket.date(),
            "likes": likes,
            "comments": comments,
            "shares": shares,
            "reach": reach,
        },
    )
