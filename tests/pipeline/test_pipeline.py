"""The publishing pipeline end to end, minus Kafka itself: real database, real Redis,
the real worker and result code, a fake platform whose "remote" posts live in Redis."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import select

from backend.app.adapters.fake import SimulatedWorkerCrash
from backend.app.core import db
from backend.app.core.redis import TokenBucket
from backend.app.events.messages import PublishDeadLettered, PublishResult
from backend.app.models import OutboxMessage, PublishAttempt
from backend.app.pipeline.queueing import requeue_stale, run_scheduler_pass
from backend.app.pipeline.relay import relay_once
from backend.app.pipeline.results import apply_result
from backend.app.pipeline.worker import process_request
from backend.app.services import post_service
from tests.pipeline.conftest import Harness


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


async def reload(h: Harness, post):
    return await post_service.get_post(h.session, h.person.workspace_id, post.id)


async def attempts(h: Harness, target_id):
    return list(
        (
            await h.session.scalars(
                select(PublishAttempt)
                .where(PublishAttempt.target_id == target_id)
                .order_by(PublishAttempt.number)
            )
        ).all()
    )


async def make_due(h: Harness, post) -> None:
    for t in post.targets:
        t.next_attempt_at = _now() - dt.timedelta(seconds=1)
    await h.session.flush()


async def crash_once(h: Harness) -> None:
    (row,) = await h.unsent()
    with pytest.raises(SimulatedWorkerCrash):
        await h.deliver(row)


async def lease_expires(h: Harness) -> None:
    assert await requeue_stale(h.session, _now() + dt.timedelta(minutes=10)) == 1


class TestHappyPath:
    async def test_one_post_goes_out_once(self, harness: Harness):
        acc = await harness.account("page-1")
        post = await harness.publish(await harness.post(acc))
        assert post.status == "queued"
        results = await harness.run_all()
        assert [r.outcome for r in results] == ["succeeded"]
        done = await reload(harness, post)
        assert done.status == "published" and done.published_at is not None
        assert done.targets[0].platform_post_id == results[0].platform_post_id
        assert len(await harness.platform.posts("page-1")) == 1

    async def test_a_result_applies_in_a_session_that_has_nothing_cached(self, harness: Harness):
        # The result consumer opens a fresh session per message. Everything the code needs
        # must be loaded explicitly: lazy loading is not possible with async sessions.
        acc = await harness.account("page-1")
        post = await harness.publish(await harness.post(acc))
        (row,) = await harness.unsent()
        result = await harness.deliver(row)
        assert isinstance(result, PublishResult)
        harness.session.expunge_all()
        assert await apply_result(harness.session, result) is True
        assert (await reload(harness, post)).status == "published"

    async def test_a_duplicate_message_does_nothing(self, harness: Harness):
        acc = await harness.account("page-1")
        post = await harness.publish(await harness.post(acc))
        (row,) = await harness.unsent()
        first = await harness.deliver(row)
        assert isinstance(first, PublishResult)
        await apply_result(harness.session, first)
        assert await harness.deliver(row) is None  # the target is no longer queued
        assert await apply_result(harness.session, first) is False  # same result twice
        assert len(await harness.platform.posts("page-1")) == 1
        assert (await reload(harness, post)).status == "published"

    async def test_two_targets_one_failing_gives_partially_failed(self, harness: Harness):
        good, bad = await harness.account("page-1"), await harness.account("fake-always-perm")
        post = await harness.publish(await harness.post(good, bad))
        await harness.run_all()
        done = await reload(harness, post)
        assert done.status == "partially_failed"
        assert sorted(t.status for t in done.targets) == ["failed", "published"]

    async def test_unreadable_messages_are_dead_lettered(self, harness: Harness):
        out = await process_request(
            db.get_session_factory(), harness.adapter, harness.bucket, b"{not json"
        )
        assert isinstance(out, PublishDeadLettered) and out.reason == "unreadable message"


class TestRetries:
    async def test_transient_failures_back_off_then_succeed(self, harness: Harness):
        acc = await harness.account("fake-transient-2")
        post = await harness.publish(await harness.post(acc))
        for expected_wait in (60, 300):
            (r,) = await harness.run_all()
            assert r.outcome == "failed_transient"
            post = await reload(harness, post)
            target = post.targets[0]
            assert target.status == "waiting"
            wait = (target.next_attempt_at - _now()).total_seconds()
            assert expected_wait - 5 < wait <= expected_wait
            await make_due(harness, post)
            assert (await run_scheduler_pass(harness.session))["due_retries"] == 1
        (r,) = await harness.run_all()
        assert r.outcome == "succeeded"
        done = await reload(harness, post)
        assert done.status == "published"
        assert [a.state for a in await attempts(harness, done.targets[0].id)] == [
            "failed_transient",
            "failed_transient",
            "succeeded",
        ]

    async def test_permanent_failure_is_not_retried(self, harness: Harness):
        acc = await harness.account("fake-always-perm")
        post = await harness.publish(await harness.post(acc))
        await harness.run_all()
        done = await reload(harness, post)
        assert done.status == "failed" and done.targets[0].next_attempt_at is None
        assert (await run_scheduler_pass(harness.session))["due_retries"] == 0

    async def test_out_of_attempts_fails_and_dead_letters(self, harness: Harness):
        acc = await harness.account("fake-always-transient")
        post = await harness.publish(await harness.post(acc))
        for _ in range(4):  # publish_max_attempts defaults to 4
            await harness.run_all()
            post = await reload(harness, post)
            await make_due(harness, post)
            await run_scheduler_pass(harness.session)
        done = await reload(harness, post)
        assert done.status == "failed" and done.targets[0].attempt_count == 4
        dlq = [r for r in await harness.unsent() if r.topic.endswith("dlq")]
        assert len(dlq) == 1

    async def test_manual_retry_gets_a_fresh_budget(self, harness: Harness):
        acc = await harness.account("fake-perm-1")
        post = await harness.publish(await harness.post(acc))
        await harness.run_all()
        assert (await reload(harness, post)).status == "failed"
        retried = await post_service.retry_post(
            harness.session, harness.person.workspace_id, harness.person.user_id, post.id
        )
        assert retried.status == "queued"
        await harness.run_all()
        assert (await reload(harness, post)).status == "published"


class TestRateLimit:
    async def test_an_empty_bucket_defers_without_an_attempt(self, harness: Harness):
        harness.bucket = TokenBucket(harness.client, capacity=1, refill_per_second=0.01)
        acc = await harness.account("page-1")
        first = await harness.publish(await harness.post(acc, content="one"))
        second = await harness.publish(await harness.post(acc, content="two"))
        results = await harness.run_all()
        assert sorted(r.outcome for r in results) == ["deferred", "succeeded"]
        posts = [await reload(harness, first), await reload(harness, second)]
        deferred = next(p for p in posts if p.targets[0].status == "waiting")
        assert deferred.targets[0].attempt_count == 0 and deferred.status == "queued"
        assert len(await harness.platform.posts("page-1")) == 1


class TestCrashRecovery:
    async def test_crash_after_the_platform_accepted_does_not_duplicate(self, harness: Harness):
        acc = await harness.account("fake-crash-after")
        post = await harness.publish(await harness.post(acc))
        await crash_once(harness)
        assert len(await harness.platform.posts("fake-crash-after")) == 1
        target = (await reload(harness, post)).targets[0]
        assert target.status == "publishing"  # the crash marker was committed first

        await lease_expires(harness)  # the sweep marks the attempt unknown, queues it again
        await harness.session.refresh(target)
        assert target.status == "queued"

        await harness.run_all()
        done = await reload(harness, post)
        assert done.status == "published"
        assert len(await harness.platform.posts("fake-crash-after")) == 1  # still one post
        assert [a.state for a in await attempts(harness, done.targets[0].id)] == [
            "unknown",
            "succeeded",
        ]

    async def test_crash_before_the_platform_posts_exactly_once_after_recovery(
        self, harness: Harness
    ):
        acc = await harness.account("fake-crash-before")
        post = await harness.publish(await harness.post(acc))
        await crash_once(harness)
        assert await harness.platform.posts("fake-crash-before") == []
        await lease_expires(harness)
        await harness.run_all()
        assert (await reload(harness, post)).status == "published"
        assert len(await harness.platform.posts("fake-crash-before")) == 1

    async def test_when_the_platform_cannot_be_asked_a_person_decides(self, harness: Harness):
        acc = await harness.account("fake-crash-unreachable")
        post = await harness.publish(await harness.post(acc))
        await crash_once(harness)
        await lease_expires(harness)
        results = await harness.run_all()
        assert [r.outcome for r in results] == ["needs_review"]
        done = await reload(harness, post)
        assert done.status == "needs_review"

        again = await post_service.resolve_target(
            harness.session,
            harness.person.workspace_id,
            harness.person.user_id,
            post.id,
            done.targets[0].id,
            posted=False,
        )
        assert again.status == "queued"  # "it did not go out": send it again

    async def test_resolving_as_posted_records_it_published(self, harness: Harness):
        acc = await harness.account("fake-crash-unreachable")
        post = await harness.publish(await harness.post(acc))
        await crash_once(harness)
        await lease_expires(harness)
        await harness.run_all()
        target = (await reload(harness, post)).targets[0]
        done = await post_service.resolve_target(
            harness.session,
            harness.person.workspace_id,
            harness.person.user_id,
            post.id,
            target.id,
            posted=True,
        )
        assert done.status == "published"

    async def test_a_fresh_lease_is_left_alone(self, harness: Harness):
        acc = await harness.account("fake-crash-before")
        await harness.publish(await harness.post(acc))
        await crash_once(harness)
        assert await requeue_stale(harness.session, _now()) == 0


class TestScheduler:
    async def test_due_posts_are_queued_and_future_ones_are_not(self, harness: Harness):
        acc = await harness.account("page-1")
        due = await harness.post(acc, content="due")
        later = await harness.post(acc, content="later")
        uid, wid = harness.person.user_id, harness.person.workspace_id
        for p, hours in ((due, 1), (later, 5)):
            await post_service.schedule_post(
                harness.session, wid, uid, p.id, _now() + dt.timedelta(hours=hours)
            )
        (await reload(harness, due)).scheduled_at = _now() - dt.timedelta(seconds=1)
        await harness.session.flush()
        assert (await run_scheduler_pass(harness.session))["due_posts"] == 1
        assert (await reload(harness, due)).status == "queued"
        assert (await reload(harness, later)).status == "scheduled"
        assert (await run_scheduler_pass(harness.session))["due_posts"] == 0  # not twice
        assert len(await harness.unsent()) == 1


class Producer:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[str, bytes, bytes]] = []
        self.fail = fail

    async def send_and_wait(self, topic: str, value: bytes, key: bytes) -> None:
        if self.fail:
            raise ConnectionError("kafka is down")
        self.sent.append((topic, value, key))


class TestRelay:
    async def test_rows_are_sent_oldest_first_and_marked(self, harness: Harness):
        acc = await harness.account("page-1")
        await harness.publish(await harness.post(acc, content="a"))
        await harness.publish(await harness.post(acc, content="b"))
        producer = Producer()
        assert await relay_once(harness.session, producer) == 2
        assert {k for _, _, k in producer.sent} == {str(acc.id).encode()}
        assert await relay_once(harness.session, producer) == 0
        assert await harness.unsent() == []

    async def test_a_kafka_failure_leaves_the_rows_unsent(self, harness: Harness):
        acc = await harness.account("page-1")
        await harness.publish(await harness.post(acc))
        with pytest.raises(ConnectionError):
            await relay_once(harness.session, Producer(fail=True))
        rows = (await harness.session.scalars(select(OutboxMessage))).all()
        assert rows and all(r.sent_at is None for r in rows)
