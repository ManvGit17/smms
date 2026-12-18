"""Putting work into the pipeline.

Everything here changes database state and writes the matching outbox rows **in the same
transaction**, so a target is never marked `queued` without its message existing, and a
message never exists for a state change that was rolled back.

The scheduler functions run as system actors across all workspaces (no user is calling),
so they query unscoped; each row carries its own workspace id, and the events keep it.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.settings import get_settings
from backend.app.core.telemetry import inject_kafka_headers
from backend.app.events.messages import PublishRequested, Topics, idempotency_key
from backend.app.models import AuditLog, OutboxMessage, Post, PostTarget, PublishAttempt
from backend.app.pipeline.state import compute_post_status


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def add_outbox(
    session: AsyncSession, topic: str, key: str, event_payload: dict[str, object]
) -> None:
    payload = dict(event_payload)
    headers = inject_kafka_headers()
    if headers:
        payload["_trace"] = {k: v.decode("utf-8") for k, v in headers}
    session.add(OutboxMessage(topic=topic, key=key, payload=payload))


def enqueue_target(session: AsyncSession, post: Post, target: PostTarget) -> None:
    """Mark one target queued and write its message. Keyed by the social account, so one
    account's posts stay in order on one Kafka partition."""
    event = PublishRequested(
        idempotency_key=idempotency_key(post.id, target.social_account_id),
        workspace_id=post.workspace_id,
        post_id=post.id,
        target_id=target.id,
        social_account_id=target.social_account_id,
        platform=target.social_account.platform,
        attempt_no=target.attempt_count + 1,
    )
    target.status = "queued"
    target.next_attempt_at = None
    add_outbox(
        session, Topics.from_settings().requested, str(target.social_account_id),
        event.model_dump(mode="json"),
    )  # fmt: skip


def apply_post_status(post: Post, now: dt.datetime | None = None) -> None:
    """Recompute the post's status from its targets (they must be loaded)."""
    now = now or utcnow()
    post.status = compute_post_status(t.status for t in post.targets)
    if post.status in ("published", "partially_failed") and post.published_at is None:
        post.published_at = now


async def queue_post(session: AsyncSession, post: Post) -> None:
    """Send a draft or scheduled post out now: every target that has not gone out yet."""
    for target in post.targets:
        if target.status in ("pending", "waiting"):
            enqueue_target(session, post, target)
    apply_post_status(post)
    await session.flush()


async def requeue_failed(session: AsyncSession, post: Post) -> int:
    """A person's manual retry: send the failed targets again, with a fresh attempt
    budget. Targets that already published are left alone."""
    count = 0
    for target in post.targets:
        if target.status == "failed":
            target.attempts_base = target.attempt_count
            target.error = None
            enqueue_target(session, post, target)
            count += 1
    post.message = None
    apply_post_status(post)
    await session.flush()
    return count


async def schedule_due(session: AsyncSession, now: dt.datetime, limit: int = 100) -> int:
    """Queue scheduled posts whose time has come. `SKIP LOCKED` lets several schedulers
    run at once without ever taking the same post; a post someone is editing right now
    is skipped and picked up on the next pass."""
    stmt = (
        select(Post)
        .where(Post.status == "scheduled", Post.scheduled_at <= now)
        .options(selectinload(Post.targets).selectinload(PostTarget.social_account))
        .order_by(Post.scheduled_at, Post.id)
        .limit(limit)
        .with_for_update(skip_locked=True, of=Post)
    )
    posts = (await session.scalars(stmt)).all()
    for post in posts:
        await queue_post(session, post)
        session.add(
            AuditLog(
                workspace_id=post.workspace_id,
                user_id=None,
                action="post.queued",
                details={"post": str(post.id), "by": "scheduler"},
            )
        )
    return len(posts)


async def requeue_due_waiting(session: AsyncSession, now: dt.datetime, limit: int = 100) -> int:
    """Targets that were told to wait (a retry back-off, or an empty rate limit) and whose
    wait is over. This is where retries live: in Postgres, never in Kafka."""
    stmt = (
        select(PostTarget)
        .where(PostTarget.status == "waiting", PostTarget.next_attempt_at <= now)
        .options(selectinload(PostTarget.social_account))
        .order_by(PostTarget.next_attempt_at, PostTarget.id)
        .limit(limit)
        .with_for_update(skip_locked=True, of=PostTarget)
    )
    targets = (await session.scalars(stmt)).all()
    for target in targets:
        post = await _load_post(session, target.post_id)
        enqueue_target(session, post, target)
        apply_post_status(post, now)
    await session.flush()
    return len(targets)


async def requeue_stale(session: AsyncSession, now: dt.datetime, limit: int = 100) -> int:
    """Targets stuck in `publishing`: the worker that took them has not finished within
    the lease, so it is presumed dead. The attempt is marked `unknown` (we cannot know
    whether the platform got the post) and the target is queued again; the next worker
    sees the unknown attempt and reconciles with the platform before sending anything."""
    cutoff = now - dt.timedelta(seconds=get_settings().publish_lease_seconds)
    stmt = (
        select(PostTarget)
        .join(PublishAttempt, PublishAttempt.id == PostTarget.last_attempt_id)
        .where(
            PostTarget.status == "publishing",
            PublishAttempt.state == "publishing",
            PublishAttempt.started_at < cutoff,
        )
        .options(selectinload(PostTarget.social_account))
        .execution_options(populate_existing=True)
        .limit(limit)
        .with_for_update(skip_locked=True, of=PostTarget)
    )
    targets = (await session.scalars(stmt)).all()
    for target in targets:
        attempt = await session.get(PublishAttempt, target.last_attempt_id)
        if attempt is not None:
            attempt.state = "unknown"
            attempt.finished_at = now
            attempt.error = "The worker did not finish (presumed dead)."
        target.last_attempt_state = "unknown"
        post = await _load_post(session, target.post_id)
        enqueue_target(session, post, target)
        apply_post_status(post, now)
    await session.flush()
    return len(targets)


async def _load_post(session: AsyncSession, post_id: uuid.UUID) -> Post:
    stmt = (
        select(Post)
        .where(Post.id == post_id)
        .options(selectinload(Post.targets).selectinload(PostTarget.social_account))
        .execution_options(populate_existing=True)
    )
    return (await session.scalars(stmt)).one()


async def run_scheduler_pass(
    session: AsyncSession, now: dt.datetime | None = None
) -> dict[str, int]:
    """One pass of everything the scheduler does. Returns how many of each it queued."""
    now = now or utcnow()
    return {
        "due_posts": await schedule_due(session, now),
        "due_retries": await requeue_due_waiting(session, now),
        "stale": await requeue_stale(session, now),
    }
