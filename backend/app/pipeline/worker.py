"""What a publisher worker does with one `publish.requested` message.

`process_request` does all the work and *returns the event to emit* (a result, or a
dead-letter notice) or None if the message needs nothing. It never talks to Kafka, which
keeps the logic testable on its own; `workers/publisher.py` wraps it with the Kafka loop
and commits the offset only after the returned event has been produced.

The order of steps is the safety argument:

1. Lock the target row (`FOR UPDATE SKIP LOCKED`). If another worker holds it, or the
   target is not `queued` (already done, already being processed), this message is a
   duplicate: do nothing. A worker that died holding a target is recovered by the
   scheduler's lease sweep, not here.
2. If the previous attempt did not finish cleanly (it is `publishing` or `unknown`), the
   platform may already have the post. Ask it (`find_recent`) **before** sending anything:
   found means record success; cannot ask means a person decides; not found means go on.
3. Take a token from the account's rate-limit bucket. An empty bucket means *defer*: the
   target is told to wait, and this worker moves on to the next message.
4. Write the attempt as `publishing` and **commit it before calling the platform**. If the
   worker dies during the call, that row is how the next one knows to reconcile.
5. Call the platform with a timeout.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import math
import uuid
from dataclasses import dataclass

from opentelemetry.trace import SpanKind
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from backend.app.adapters.base import (
    PermanentPlatformError,
    PlatformAdapter,
    PublishRequest,
    ReconcileUnavailable,
    TransientPlatformError,
)
from backend.app.adapters.registry import get_adapter_for_account
from backend.app.core.metrics import PUBLISH_ATTEMPTS, PUBLISH_DLQ, PUBLISH_RETRIES
from backend.app.core.redis import TokenBucket
from backend.app.core.settings import get_settings
from backend.app.core.telemetry import get_tracer
from backend.app.events.messages import (
    PublishDeadLettered,
    PublishRequested,
    PublishResult,
    UnreadableMessage,
    parse,
)
from backend.app.models import Post, PostTarget, PublishAttempt, SocialAccount

logger = logging.getLogger(__name__)

# How far before our first attempt a matching post on the platform still counts as ours.
# Our clock and the platform's can disagree a little.
RECONCILE_SKEW = dt.timedelta(minutes=5)


@dataclass(frozen=True)
class Work:
    """A claimed attempt, ready to send. Plain data: no database objects escape."""

    request: PublishRequested
    attempt_id: uuid.UUID
    attempt_no: int
    publish: PublishRequest
    adapter: PlatformAdapter


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _result(
    request: PublishRequested,
    outcome: str,
    attempt_id: uuid.UUID | None,
    attempt_no: int,
    **extra: object,
) -> PublishResult:
    return PublishResult(
        idempotency_key=request.idempotency_key,
        workspace_id=request.workspace_id,
        post_id=request.post_id,
        target_id=request.target_id,
        attempt_id=attempt_id,
        attempt_no=attempt_no,
        outcome=outcome,
        **extra,
    )


async def process_request(
    factory: async_sessionmaker[AsyncSession],
    adapter: PlatformAdapter,
    bucket: TokenBucket,
    raw: bytes | None,
) -> PublishResult | PublishDeadLettered | None:
    """Handle one message. Returns the event to emit, or None to just acknowledge it."""
    try:
        request = parse(PublishRequested, raw)
    except UnreadableMessage as e:
        # A poison message must not block the partition: dead-letter it and move on.
        logger.warning("dead-lettering an unreadable publish request: %s", e)
        PUBLISH_DLQ.labels("unreadable").inc()
        return PublishDeadLettered(reason="unreadable message", detail=str(e))

    claimed = await _claim(factory, adapter, bucket, request)
    if claimed is None or isinstance(claimed, PublishResult):
        if isinstance(claimed, PublishResult) and claimed.outcome == "deferred":
            PUBLISH_RETRIES.labels(request.platform, "rate_limited").inc()
        return claimed
    return await _publish(adapter, claimed)


async def _open_attempt(
    session: AsyncSession, target: PostTarget, post: Post, number: int, now: dt.datetime
) -> PublishAttempt:
    attempt = PublishAttempt(target_id=target.id, number=number, state="publishing", started_at=now)
    session.add(attempt)
    await session.flush()
    target.attempt_count += 1
    target.status = "publishing"
    target.last_attempt_id = attempt.id
    target.last_attempt_state = "publishing"
    post.status = "publishing"
    return attempt


async def _claim(
    factory: async_sessionmaker[AsyncSession],
    adapter: PlatformAdapter,
    bucket: TokenBucket,
    request: PublishRequested,
) -> Work | PublishResult | None:
    async with factory() as session:
        target = (
            await session.scalars(
                select(PostTarget)
                .where(PostTarget.id == request.target_id)
                .options(
                    selectinload(PostTarget.social_account).selectinload(SocialAccount.oauth_token),
                    selectinload(PostTarget.post).selectinload(Post.media),
                )
                .execution_options(populate_existing=True)
                .with_for_update(skip_locked=True, of=PostTarget)
            )
        ).first()
        if target is None or target.status != "queued":
            await session.rollback()
            return None  # a duplicate, or someone else has it

        post, account, now = target.post, target.social_account, _now()
        active_adapter = (
            get_adapter_for_account(account) if account.oauth_token is not None else adapter
        )
        attempts = list(
            (
                await session.scalars(
                    select(PublishAttempt)
                    .where(PublishAttempt.target_id == target.id)
                    .order_by(PublishAttempt.number.desc())
                )
            ).all()
        )
        previous = attempts[0] if attempts else None
        number = previous.number + 1 if previous else 1
        if account.status == "needs_reauth":
            attempt = await _open_attempt(session, target, post, number, now)
            result = _result(
                request,
                "failed_permanent",
                attempt.id,
                target.attempt_count,
                error="Account authorization was revoked; please reconnect.",
            )
            await session.commit()
            return result
        needs_reconcile = previous is not None and previous.state in ("publishing", "unknown")
        if previous is not None and previous.state == "publishing":
            previous.state, previous.finished_at = "unknown", now
            previous.error = "The worker did not finish."

        send = PublishRequest(
            account_id=account.account_id,
            platform=account.platform,
            content=post.content,
            media_keys=tuple(m.object_key for m in post.media),
            attempt_no=target.attempt_count + 1,
            idempotency_token=str(target.id),
        )

        if needs_reconcile:
            unsure = [a.started_at for a in attempts if a.state in ("publishing", "unknown")]
            since = min(unsure) - RECONCILE_SKEW if unsure else now - RECONCILE_SKEW
            try:
                found = await active_adapter.find_recent(
                    account.account_id, send.fingerprint, since
                )
            except ReconcileUnavailable as e:
                attempt = await _open_attempt(session, target, post, number, now)
                result = _result(
                    request, "needs_review", attempt.id, target.attempt_count, error=str(e)
                )
                await session.commit()
                return result
            if found is not None:
                attempt = await _open_attempt(session, target, post, number, now)
                result = _result(
                    request, "succeeded", attempt.id, target.attempt_count,
                    platform_post_id=found.platform_post_id,
                    platform_url=found.url,
                )  # fmt: skip
                await session.commit()
                return result

        allowed, retry_after = await bucket.take(account.platform, str(account.id))
        if not allowed:
            used = target.attempt_count  # read before the rollback expires the object
            await session.rollback()  # nothing is written: the target simply waits
            return _result(
                request, "deferred", None, used,
                retry_after_seconds=max(1, math.ceil(retry_after)),
                error="The account's rate limit is used up.",
            )  # fmt: skip

        attempt = await _open_attempt(session, target, post, number, now)
        work = Work(request, attempt.id, target.attempt_count, send, active_adapter)
        await session.commit()  # BEFORE the platform call: this row is the crash marker
        return work


async def _publish(adapter: PlatformAdapter, work: Work) -> PublishResult:
    settings = get_settings()
    request = work.request
    tracer = get_tracer("smms.publisher")
    with tracer.start_as_current_span("platform.publish", kind=SpanKind.CLIENT) as span:
        span.set_attribute("smms.platform", request.platform)
        span.set_attribute("smms.post_id", str(request.post_id))
        span.set_attribute("smms.attempt_no", work.attempt_no)
        try:
            published = await asyncio.wait_for(
                work.adapter.publish(work.publish), timeout=settings.publish_timeout_seconds
            )
        except PermanentPlatformError as e:
            PUBLISH_ATTEMPTS.labels(request.platform, "failed_permanent").inc()
            return _result(
                request, "failed_permanent", work.attempt_id, work.attempt_no, error=str(e)
            )
        except TransientPlatformError as e:
            PUBLISH_ATTEMPTS.labels(request.platform, "failed_transient").inc()
            PUBLISH_RETRIES.labels(request.platform, "transient").inc()
            return _result(
                request, "failed_transient", work.attempt_id, work.attempt_no,
                error=str(e), retry_after_seconds=e.retry_after_seconds,
            )  # fmt: skip
        except TimeoutError:
            PUBLISH_ATTEMPTS.labels(request.platform, "ambiguous").inc()
            return _result(
                request,
                "ambiguous",
                work.attempt_id,
                work.attempt_no,
                error="The platform did not answer in time.",
            )
        except Exception as e:  # noqa: BLE001 - an adapter bug must not kill the worker
            PUBLISH_ATTEMPTS.labels(request.platform, "ambiguous").inc()
            logger.exception("unexpected error from the platform adapter")
            return _result(
                request,
                "ambiguous",
                work.attempt_id,
                work.attempt_no,
                error=f"Unexpected error: {type(e).__name__}",
            )
        PUBLISH_ATTEMPTS.labels(request.platform, "succeeded").inc()
        return _result(
            request, "succeeded", work.attempt_id, work.attempt_no,
            platform_post_id=published.platform_post_id,
            platform_url=published.url,
        )  # fmt: skip
