"""Drafts, scheduling, uploads, publishing and pagination (services, real DB)."""

import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from backend.app.core.errors import Conflict, NotFound, UploadRejected, ValidationFailed
from backend.app.models import AuditLog, MediaAsset, OutboxMessage, Post
from backend.app.services import account_service, post_service
from backend.app.services.post_service import UploadedFile

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
HTML = b"<html><script>alert(1)</script></html>"
UTC = dt.UTC


def soon(hours: int = 1) -> dt.datetime:
    return dt.datetime.now(UTC) + dt.timedelta(hours=hours)


@pytest.fixture
async def ctx(db_session, make_user):
    person = await make_user()
    account = await account_service.connect_account(
        db_session, person.workspace_id, person.user_id, "Facebook", "fb_1", "FB"
    )
    return person, account


async def draft(db_session, person, account, content="Hello", title="T", media=None):
    post = await post_service.create_draft(
        db_session, person.workspace_id, person.user_id, title, content, [account.id]
    )
    if media:
        post = await post_service.add_media(
            db_session, person.workspace_id, person.user_id, post.id, media
        )
    return post


class TestDrafts:
    async def test_create_and_read_back(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account, "Body", " Title ")
        assert (post.status, post.title, post.content) == ("draft", "Title", "Body")
        assert [t.social_account_id for t in post.targets] == [account.id]
        assert (await post_service.get_post(db_session, person.workspace_id, post.id)).id == post.id

    async def test_a_draft_may_start_empty_and_without_accounts(self, db_session, ctx):
        person, _ = ctx
        post = await post_service.create_draft(
            db_session, person.workspace_id, person.user_id, "", "", []
        )
        assert post.status == "draft" and post.targets == [] and post.media == []

    async def test_unknown_or_foreign_accounts_are_refused(self, db_session, ctx):
        person, _ = ctx
        with pytest.raises(ValidationFailed, match="Unknown account"):
            await post_service.create_draft(
                db_session, person.workspace_id, person.user_id, "T", "c", [uuid.uuid4()]
            )

    async def test_edit_changes_only_what_is_sent(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account, "old", "keep")
        edited = await post_service.update_post(
            db_session, person.workspace_id, person.user_id, post.id, None, "new", None
        )
        assert (edited.title, edited.content) == ("keep", "new")
        assert [t.social_account_id for t in edited.targets] == [account.id]

    async def test_edit_can_replace_the_accounts(self, db_session, ctx):
        person, account = ctx
        other = await account_service.connect_account(
            db_session, person.workspace_id, person.user_id, "Twitter", "tw_1", None
        )
        post = await draft(db_session, person, account)
        edited = await post_service.update_post(
            db_session, person.workspace_id, person.user_id, post.id, None, None, [other.id]
        )
        assert [t.social_account_id for t in edited.targets] == [other.id]

    async def test_delete(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        await post_service.delete_post(db_session, person.workspace_id, person.user_id, post.id)
        with pytest.raises(NotFound):
            await post_service.get_post(db_session, person.workspace_id, post.id)

    async def test_actions_are_audited(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        await post_service.delete_post(db_session, person.workspace_id, person.user_id, post.id)
        actions = [a.action for a in await db_session.scalars(select(AuditLog))]
        assert "post.draft_created" in actions and "post.deleted" in actions


class TestUploads:
    async def test_a_valid_upload_goes_to_object_storage_and_is_recorded(
        self, db_session, ctx, storage
    ):
        person, account = ctx
        post = await draft(
            db_session, person, account, media=[UploadedFile("client-photo.jpg", JPEG)]
        )
        asset = (await db_session.scalars(select(MediaAsset))).one()
        assert (asset.mime, asset.size_bytes) == ("image/jpeg", len(JPEG))
        assert asset.object_key.startswith(f"{person.workspace_id}/") and asset.object_key.endswith(
            ".jpg"
        )
        assert "client-photo" not in asset.object_key  # the client's name is never used as the key
        assert storage.objects[asset.object_key][0] == JPEG
        assert [m.original_filename for m in post.media] == ["client-photo.jpg"]

    async def test_html_disguised_as_a_jpeg_is_refused_and_nothing_is_stored(
        self, db_session, ctx, storage
    ):
        person, account = ctx
        post = await draft(db_session, person, account)
        with pytest.raises(UploadRejected, match="not an allowed file"):
            await post_service.add_media(
                db_session,
                person.workspace_id,
                person.user_id,
                post.id,
                [UploadedFile("cat.jpg", HTML)],
            )
        assert storage.objects == {} and (await db_session.scalars(select(MediaAsset))).all() == []

    async def test_the_extension_must_match_the_content(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        with pytest.raises(UploadRejected, match="does not match"):
            await post_service.add_media(
                db_session,
                person.workspace_id,
                person.user_id,
                post.id,
                [UploadedFile("pic.jpg", PNG)],
            )

    async def test_one_bad_file_means_nothing_is_stored(self, db_session, ctx, storage):
        person, account = ctx
        post = await draft(db_session, person, account)
        with pytest.raises(UploadRejected):
            await post_service.add_media(
                db_session, person.workspace_id, person.user_id, post.id,
                [UploadedFile("good.jpg", JPEG), UploadedFile("bad.png", HTML)],
            )  # fmt: skip
        assert storage.objects == {}

    async def test_a_post_has_a_file_limit(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        with pytest.raises(ValidationFailed, match="at most"):
            await post_service.add_media(
                db_session, person.workspace_id, person.user_id, post.id,
                [UploadedFile(f"{n}.jpg", JPEG) for n in range(post_service.MAX_MEDIA_PER_POST + 1)],
            )  # fmt: skip

    async def test_removing_and_deleting_queue_the_file_for_deletion_after_commit(
        self, db_session, ctx, storage
    ):
        person, account = ctx
        post = await draft(
            db_session,
            person,
            account,
            media=[UploadedFile("a.jpg", JPEG), UploadedFile("b.png", PNG)],
        )
        first = post.media[0]
        await post_service.remove_media(
            db_session, person.workspace_id, person.user_id, post.id, first.id
        )
        assert len(storage.objects) == 2  # not committed yet, so nothing is deleted
        from backend.app.core.db import run_after_commit

        await run_after_commit(db_session)
        assert len(storage.objects) == 1
        await post_service.delete_post(db_session, person.workspace_id, person.user_id, post.id)
        await run_after_commit(db_session)
        assert storage.objects == {}

    async def test_a_rollback_never_deletes_files(self, db_session, ctx, storage):
        person, account = ctx
        post = await draft(db_session, person, account, media=[UploadedFile("a.jpg", JPEG)])
        await post_service.delete_post(db_session, person.workspace_id, person.user_id, post.id)
        db_session.info.pop("after_commit", None)  # what a rollback does: callbacks never run
        assert len(storage.objects) == 1

    async def test_read_media_round_trip_and_missing(self, db_session, ctx):
        person, account = ctx
        await draft(db_session, person, account, media=[UploadedFile("a.jpg", JPEG)])
        asset = (await db_session.scalars(select(MediaAsset))).one()
        assert await post_service.read_media(db_session, person.workspace_id, asset.id) == (
            JPEG,
            "image/jpeg",
        )
        with pytest.raises(NotFound):
            await post_service.read_media(db_session, person.workspace_id, uuid.uuid4())


class TestScheduling:
    async def test_schedule_stores_utc_whatever_offset_was_sent(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
        when = (dt.datetime.now(ist) + dt.timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        scheduled = await post_service.schedule_post(
            db_session, person.workspace_id, person.user_id, post.id, when
        )
        assert scheduled.status == "scheduled"
        assert scheduled.scheduled_at.utcoffset() == dt.timedelta(0)
        assert (scheduled.scheduled_at.hour, scheduled.scheduled_at.minute) == (4, 30)  # 10:00 IST

    async def test_a_time_without_an_offset_is_refused(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        with pytest.raises(ValidationFailed, match="offset"):
            await post_service.schedule_post(
                db_session,
                person.workspace_id,
                person.user_id,
                post.id,
                dt.datetime(2030, 1, 1, 10, 0),
            )

    async def test_the_past_is_refused(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        with pytest.raises(ValidationFailed, match="future"):
            await post_service.schedule_post(
                db_session, person.workspace_id, person.user_id, post.id, soon(-1)
            )

    async def test_a_post_needs_content_or_media_and_an_account(self, db_session, ctx):
        person, account = ctx
        empty = await post_service.create_draft(
            db_session, person.workspace_id, person.user_id, "", "", [account.id]
        )
        with pytest.raises(ValidationFailed, match="text or at least one file"):
            await post_service.schedule_post(
                db_session, person.workspace_id, person.user_id, empty.id, soon()
            )
        no_account = await post_service.create_draft(
            db_session, person.workspace_id, person.user_id, "", "Hi", []
        )
        with pytest.raises(ValidationFailed, match="at least one account"):
            await post_service.schedule_post(
                db_session, person.workspace_id, person.user_id, no_account.id, soon()
            )

    async def test_media_alone_is_enough_to_schedule(self, db_session, ctx):
        person, account = ctx
        post = await draft(
            db_session, person, account, content="", media=[UploadedFile("a.jpg", JPEG)]
        )
        scheduled = await post_service.schedule_post(
            db_session, person.workspace_id, person.user_id, post.id, soon()
        )
        assert scheduled.status == "scheduled"

    async def test_a_scheduled_post_can_be_moved(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        await post_service.schedule_post(
            db_session, person.workspace_id, person.user_id, post.id, soon(1)
        )
        later = soon(5)
        moved = await post_service.schedule_post(
            db_session, person.workspace_id, person.user_id, post.id, later
        )
        assert abs((moved.scheduled_at - later).total_seconds()) < 1

    async def test_a_published_post_cannot_be_scheduled_edited_or_deleted(
        self, db_session, ctx, force_state
    ):
        person, account = ctx
        post = await draft(db_session, person, account)
        await post_service.publish_post(db_session, person.workspace_id, person.user_id, post.id)
        await force_state(post.id, "published")
        args = (db_session, person.workspace_id, person.user_id, post.id)
        with pytest.raises(Conflict):
            await post_service.schedule_post(*args, soon())
        with pytest.raises(Conflict):
            await post_service.update_post(*args, "x", None, None)
        with pytest.raises(Conflict):
            await post_service.delete_post(*args)
        with pytest.raises(Conflict):
            await post_service.add_media(*args, [UploadedFile("a.jpg", JPEG)])


class TestPublishing:
    async def test_publishing_queues_the_post_and_writes_the_outbox_in_one_step(
        self, db_session, ctx
    ):
        person, account = ctx
        post = await draft(db_session, person, account)
        queued = await post_service.publish_post(
            db_session, person.workspace_id, person.user_id, post.id
        )
        assert queued.status == "queued" and queued.published_at is None
        assert [(t.status, t.attempt_count) for t in queued.targets] == [("queued", 0)]
        rows = (await db_session.scalars(select(OutboxMessage))).all()
        assert len(rows) == 1 and rows[0].sent_at is None
        assert rows[0].payload["target_id"] == str(queued.targets[0].id)
        assert rows[0].key == str(account.id)  # keyed by account: one account stays in order

    async def test_failure_then_retry_gets_a_fresh_attempt_budget(
        self, db_session, ctx, force_state
    ):
        person, account = ctx
        post = await draft(db_session, person, account)
        await post_service.publish_post(db_session, person.workspace_id, person.user_id, post.id)
        failed = await force_state(post.id, "failed", "boom")
        assert failed.status == "failed" and failed.message == "boom"
        retried = await post_service.retry_post(
            db_session, person.workspace_id, person.user_id, post.id
        )
        target = retried.targets[0]
        assert retried.status == "queued" and target.status == "queued"
        assert target.attempts_base == target.attempt_count == 1 and target.error is None
        assert len((await db_session.scalars(select(OutboxMessage))).all()) == 2

    async def test_only_failed_posts_can_be_retried(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        with pytest.raises(Conflict):
            await post_service.retry_post(db_session, person.workspace_id, person.user_id, post.id)

    async def test_publishing_needs_content_and_an_account(self, db_session, ctx):
        person, _ = ctx
        post = await post_service.create_draft(
            db_session, person.workspace_id, person.user_id, "", "Hi", []
        )
        with pytest.raises(ValidationFailed):
            await post_service.publish_post(
                db_session, person.workspace_id, person.user_id, post.id
            )

    async def test_a_scheduled_post_can_be_published_now(self, db_session, ctx):
        person, account = ctx
        post = await draft(db_session, person, account)
        await post_service.schedule_post(
            db_session, person.workspace_id, person.user_id, post.id, soon()
        )
        queued = await post_service.publish_post(
            db_session, person.workspace_id, person.user_id, post.id
        )
        assert queued.status == "queued" and queued.scheduled_at is not None


class TestListing:
    async def _make(self, db_session, person, account, n):
        for i in range(n):
            await draft(db_session, person, account, f"post {i}")

    async def test_paging_covers_every_post_once_newest_first(self, db_session, ctx):
        person, account = ctx
        await self._make(db_session, person, account, 7)
        seen, cursor = [], None
        for _ in range(10):
            page = await post_service.list_posts(
                db_session, person.workspace_id, ["draft"], "created_desc", cursor, 3
            )
            seen += [p.content for p in page.items]
            cursor = page.next_cursor
            if cursor is None:
                break
        assert seen == [f"post {i}" for i in reversed(range(7))]

    async def test_a_new_post_between_pages_does_not_shift_the_next_page(self, db_session, ctx):
        """The reason for cursors: offset paging would repeat an item here."""
        person, account = ctx
        await self._make(db_session, person, account, 4)
        first = await post_service.list_posts(
            db_session, person.workspace_id, ["draft"], "created_desc", None, 2
        )
        await draft(db_session, person, account, "arrived in between")
        second = await post_service.list_posts(
            db_session, person.workspace_id, ["draft"], "created_desc", first.next_cursor, 2
        )
        assert {p.id for p in first.items}.isdisjoint({p.id for p in second.items})
        assert [p.content for p in second.items] == ["post 1", "post 0"]

    async def test_scheduled_posts_can_be_listed_soonest_first(self, db_session, ctx):
        person, account = ctx
        ids = []
        for hours in (5, 1, 3):
            post = await draft(db_session, person, account, f"in {hours}h")
            await post_service.schedule_post(
                db_session, person.workspace_id, person.user_id, post.id, soon(hours)
            )
            ids.append(post.content)
        page = await post_service.list_posts(
            db_session, person.workspace_id, ["scheduled"], "scheduled_asc", None, 10
        )
        assert [p.content for p in page.items] == ["in 1h", "in 3h", "in 5h"]

    async def test_status_filter(self, db_session, ctx):
        person, account = ctx
        await draft(db_session, person, account, "only a draft")
        page = await post_service.list_posts(
            db_session, person.workspace_id, ["published"], "created_desc", None, 10
        )
        assert page.items == [] and page.next_cursor is None

    async def test_posts_are_stored_with_database_generated_time_ordered_ids(self, db_session, ctx):
        person, account = ctx
        a = await draft(db_session, person, account, "a")
        b = await draft(db_session, person, account, "b")
        assert a.id.version == 7 and b.id.version == 7 and a.id < b.id
        assert isinstance(a, Post)
