"""Applying a `publish.result` event to the database.

This is the **only** place that records the outcome of a publish attempt, and it is
written to be idempotent: Kafka may deliver a result more than once, and applying the
same attempt's result twice must change nothing.

The retry policy lives here:
- a definite failure the platform called permanent goes straight to `failed`;
- a transient failure waits (back-off 1 min, 5 min, 30 min by default, never sooner than
  the platform asked) and the scheduler sends it again from Postgres;
- once the attempt budget is used up the target is `failed` and a dead-letter notice is
  written; if the last attempt was ambiguous (the post may exist) it is `needs_review`
  instead, because a duplicate public post cannot be taken back.
"""

from __future__ import annotations

import datetime as dt
import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.settings import get_settings
from backend.app.events.messages import PublishDeadLettered, PublishResult, Topics
from backend.app.models import AuditLog, Post, PostTarget, PublishAttempt, SocialAccount
from backend.app.pipeline.queueing import add_outbox, apply_post_status
from backend.app.pipeline.state import backoff_seconds, out_of_attempts

logger = logging.getLogger(__name__)

DONE = ("published", "failed", "needs_review")


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


async def apply_result(session: AsyncSession, result: PublishResult) -> bool:
    """Apply one result. Returns True if it changed anything, False if it was a
    duplicate, stale, or for something that no longer exists."""
    settings = get_settings()
    now = _now()
    target = (
        await session.scalars(
            select(PostTarget)
            .where(PostTarget.id == result.target_id)
            .options(
                selectinload(PostTarget.social_account).selectinload(SocialAccount.oauth_token)
            )
            .execution_options(populate_existing=True)
            .with_for_update(of=PostTarget)
        )
    ).first()
    if target is None:
        return False
    # Capture before loading Post: `selectinload(Post.targets)` with `populate_existing`
    # refreshes `target` and unloads `target.social_account`.
    social_account = target.social_account
    has_oauth_token = social_account.oauth_token is not None
    # The post is loaded on its own: loading it through the target would have the nested
    # `Post.targets` load refresh this very target and silently unload its `post`.
    post = (
        await session.scalars(
            select(Post)
            .where(Post.id == target.post_id)
            .options(selectinload(Post.targets))
            .execution_options(populate_existing=True)
        )
    ).one()
    before = post.status

    if result.outcome == "deferred":
        if target.status != "queued":
            return False  # a duplicate, or the target moved on
        newest = await session.scalar(
            select(func.max(PublishAttempt.number)).where(PublishAttempt.target_id == target.id)
        )
        session.add(
            PublishAttempt(
                target_id=target.id, number=(newest or 0) + 1, state="deferred",
                started_at=now, finished_at=now, error=result.error,
            )
        )  # fmt: skip
        target.status = "waiting"
        target.next_attempt_at = now + dt.timedelta(seconds=result.retry_after_seconds or 1)
        return await _finish(session, post, before, now, changed=True)

    attempt = await session.get(PublishAttempt, result.attempt_id) if result.attempt_id else None
    if attempt is None or attempt.target_id != target.id:
        return False
    late_success = (
        attempt.state == "unknown" and result.outcome == "succeeded" and target.status not in DONE
    )
    if attempt.state != "publishing" and not late_success:
        return False  # this attempt's result was already applied

    attempt.finished_at = now
    attempt.error = result.error
    match result.outcome:
        case "succeeded":
            attempt.state, attempt.platform_post_id = "succeeded", result.platform_post_id
            target.status, target.error = "published", None
            target.platform_post_id = result.platform_post_id
            target.platform_url = result.platform_url
            target.next_attempt_at = None
        case "failed_permanent":
            attempt.state = "failed_permanent"
            target.status, target.error, target.next_attempt_at = "failed", result.error, None
            err_l = (result.error or "").lower()
            if has_oauth_token and (
                "revoked" in err_l or "authorization" in err_l or "expired" in err_l
            ):
                social_account.status = "needs_reauth"
                social_account.needs_reauth_reason = result.error
        case "needs_review":
            attempt.state = "unknown"
            target.status, target.error, target.next_attempt_at = "needs_review", result.error, None
        case "failed_transient" | "ambiguous":
            ambiguous = result.outcome == "ambiguous"
            attempt.state = "unknown" if ambiguous else "failed_transient"
            target.error = result.error
            if out_of_attempts(
                target.attempt_count, target.attempts_base, settings.publish_max_attempts
            ):
                target.next_attempt_at = None
                target.status = "needs_review" if ambiguous else "failed"
                if not ambiguous:
                    add_outbox(
                        session, Topics.from_settings().dlq, str(target.social_account_id),
                        PublishDeadLettered(
                            idempotency_key=result.idempotency_key, post_id=post.id,
                            target_id=target.id, reason="out of attempts", detail=result.error,
                        ).model_dump(mode="json"),
                    )  # fmt: skip
            else:
                used = target.attempt_count - target.attempts_base
                wait = backoff_seconds(
                    used, settings.retry_backoff_seconds, result.retry_after_seconds
                )
                target.status = "waiting"
                target.next_attempt_at = now + dt.timedelta(seconds=wait)
        case _:  # pragma: no cover - the Literal covers every outcome
            return False
    target.last_attempt_state = attempt.state
    return await _finish(session, post, before, now, changed=True)


async def _finish(
    session: AsyncSession, post: Post, before: str, now: dt.datetime, changed: bool
) -> bool:
    apply_post_status(post, now)
    errors = [t.error for t in post.targets if t.error]
    post.message = (
        "Post published successfully."
        if post.status == "published"
        else (errors[-1] if errors else None)
    )
    if post.status != before and post.status in (
        "published",
        "partially_failed",
        "failed",
        "needs_review",
    ):
        action = {"published": "post.published", "needs_review": "post.needs_review"}.get(
            post.status, "post.publish_failed"
        )
        session.add(
            AuditLog(
                workspace_id=post.workspace_id,
                user_id=None,
                action=action,
                details={"post": str(post.id), "status": post.status},
            )
        )
    await session.flush()
    return changed
