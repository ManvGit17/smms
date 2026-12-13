"""Drafts, scheduled posts, publishing and media, per workspace.

Everything here is workspace-scoped through the repositories. Times are stored as UTC
`timestamptz`; API clients send times with an offset, so there is no ambiguity. Publishing
to platforms happens in the pipeline (backend/app/pipeline): this module only queues.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import logging
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.db import after_commit
from backend.app.core.errors import Conflict, NotFound, UploadRejected, ValidationFailed
from backend.app.core.media_types import ALLOWED_TYPES, HEADER_BYTES, extension_matches, sniff
from backend.app.core.platform_rules import validate_variant
from backend.app.core.storage import get_storage
from backend.app.models import Post, SocialAccount
from backend.app.pipeline.queueing import (
    apply_post_status,
    enqueue_target,
    queue_post,
    requeue_failed,
)
from backend.app.repositories.scoped import (
    AuditRepository,
    MediaRepository,
    Page,
    PostRepository,
    SocialAccountRepository,
)

logger = logging.getLogger(__name__)

EDITABLE = ("draft", "scheduled")
PENDING_STATUSES = ("scheduled", "queued", "publishing")
FINISHED_STATUSES = ("published", "partially_failed", "failed")
MAX_MEDIA_PER_POST = 10


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass(frozen=True)
class UploadedFile:
    filename: str
    data: bytes


# ---------------------------------------------------------------- uploads
def safe_filename(name: str) -> str:
    """Keep only the file's own name, with letters, digits, dot, dash and underscore.
    The extension survives even when nothing else of the name does."""
    base = re.split(r"[\\/]", name or "")[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base)
    stem, dot, ext = cleaned.rpartition(".")
    if not dot:  # no extension
        return cleaned.strip("._")[:200] or "file"
    stem = stem.strip("._") or "file"
    ext = ext.strip("._")
    return f"{stem[:190]}.{ext[:10]}" if ext else stem[:190]


def check_upload(file: UploadedFile) -> str:
    """Media type of an upload, decided from its first bytes; the name must agree."""
    media_type = sniff(file.data[:HEADER_BYTES])
    if media_type is None:
        raise UploadRejected(
            f"'{safe_filename(file.filename)}' is not an allowed file. Upload JPEG, PNG, GIF "
            "or WebP images, or MP4, MOV or WebM videos."
        )
    if not extension_matches(file.filename, media_type):
        raise UploadRejected(
            f"'{safe_filename(file.filename)}' has an extension that does not match its content."
        )
    return media_type


async def _store_files(
    session: AsyncSession, workspace_id: uuid.UUID, post: Post, files: Sequence[UploadedFile]
) -> None:
    """Check every file first, then store them all: one bad file rejects the request."""
    if len(post.media) + len(files) > MAX_MEDIA_PER_POST:
        raise ValidationFailed(f"A post can have at most {MAX_MEDIA_PER_POST} files.")
    checked = [(f, check_upload(f)) for f in files]
    storage = get_storage()
    media = MediaRepository(session, workspace_id)
    stored: list[str] = []
    try:
        for file, media_type in checked:
            ext, mime = ALLOWED_TYPES[media_type]
            key = f"{workspace_id}/{uuid.uuid4().hex}.{ext}"
            await asyncio.to_thread(storage.put, key, io.BytesIO(file.data), mime)
            stored.append(key)
            await media.add(
                post=post,
                object_key=key,
                original_filename=safe_filename(file.filename),
                mime=mime,
                size_bytes=len(file.data),
            )
    except Exception:
        for key in stored:  # do not leave files nobody points to
            await asyncio.to_thread(storage.delete, key)
        raise


def _delete_objects_after_commit(session: AsyncSession, keys: Sequence[str]) -> None:
    """Delete stored files only after the database transaction commits, so a rollback
    never leaves rows pointing at files that are already gone."""
    storage = get_storage()
    for key in keys:

        async def delete(key: str = key) -> None:
            await asyncio.to_thread(storage.delete, key)

        after_commit(session, delete)


async def read_media(
    session: AsyncSession, workspace_id: uuid.UUID, asset_id: uuid.UUID
) -> tuple[bytes, str]:
    asset = await MediaRepository(session, workspace_id).get(asset_id)
    if asset is None:
        raise NotFound("File not found.")
    data, _stored_type = await asyncio.to_thread(get_storage().get, asset.object_key)
    return data, asset.mime


# ---------------------------------------------------------------- shared helpers
async def _accounts(
    session: AsyncSession, workspace_id: uuid.UUID, ids: Sequence[uuid.UUID]
) -> list[SocialAccount]:
    """This workspace's accounts for the given ids. Another workspace's id is refused
    exactly like one that does not exist."""
    unique = list(dict.fromkeys(ids))
    accounts = await SocialAccountRepository(session, workspace_id).get_many(unique)
    if len(accounts) != len(unique):
        raise ValidationFailed(
            "Unknown account selected.", errors=[{"field": "account_ids", "message": "unknown"}]
        )
    return accounts


async def get_post(
    session: AsyncSession, workspace_id: uuid.UUID, post_id: uuid.UUID, *, lock: bool = False
) -> Post:
    post = await PostRepository(session, workspace_id).get(post_id, lock=lock)
    if post is None:
        raise NotFound("Post not found.")
    return post


def _require_status(post: Post, allowed: Sequence[str], action: str) -> None:
    if post.status not in allowed:
        raise Conflict(f"A post that is {post.status} cannot be {action}.")


async def _audit(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, action: str, post: Post
) -> None:
    await AuditRepository(session, workspace_id).record(action, user_id, {"post": str(post.id)})


# ---------------------------------------------------------------- posts
async def list_posts(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    statuses: Sequence[str],
    sort: str,
    cursor: str | None,
    limit: int,
) -> Page[Post]:
    return await PostRepository(session, workspace_id).page(statuses, sort, cursor, limit)


async def create_draft(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    title: str,
    content: str,
    account_ids: Sequence[uuid.UUID],
) -> Post:
    accounts = await _accounts(session, workspace_id, account_ids)
    post = await PostRepository(session, workspace_id).add(
        created_by=user_id,
        title=title.strip(),
        content=content.strip(),
        status="draft",
        accounts=accounts,
    )
    await _audit(session, workspace_id, user_id, "post.draft_created", post)
    return await get_post(session, workspace_id, post.id)


async def update_post(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    post_id: uuid.UUID,
    title: str | None,
    content: str | None,
    account_ids: Sequence[uuid.UUID] | None,
) -> Post:
    post = await get_post(session, workspace_id, post_id, lock=True)
    _require_status(post, EDITABLE, "edited")
    if account_ids is not None:
        accounts = await _accounts(session, workspace_id, account_ids)
        await PostRepository(session, workspace_id).set_accounts(post, accounts)
    if title is not None:
        post.title = title.strip()
    if content is not None:
        post.content = content.strip()
    await session.flush()
    await _audit(session, workspace_id, user_id, "post.updated", post)
    return await get_post(session, workspace_id, post.id)


def _check_ready(post: Post) -> None:
    """A post must say something, go somewhere, and obey each target platform's limits
    before it is scheduled or published."""
    if not post.content and not post.media:
        raise ValidationFailed("A post needs text or at least one file.")
    if not post.targets:
        raise ValidationFailed(
            "Select at least one account.", errors=[{"field": "account_ids", "message": "required"}]
        )
    media_count = len(post.media)
    issues: list[str] = []
    for target in post.targets:
        if target.social_account is None:
            continue
        issues.extend(
            validate_variant(
                target.social_account.platform,
                post.content,
                media_count,
                allow_empty_text=media_count > 0,
            )
        )
    if issues:
        raise ValidationFailed(
            issues[0],
            errors=[{"field": "content", "message": msg} for msg in issues],
        )


async def schedule_post(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    post_id: uuid.UUID,
    scheduled_at: dt.datetime,
) -> Post:
    """Schedule a draft, or move a scheduled post to a new time."""
    if scheduled_at.tzinfo is None:
        raise ValidationFailed(
            "Give the time with an offset, for example 2026-12-01T10:00:00+05:30.",
            errors=[{"field": "scheduled_at", "message": "time zone offset required"}],
        )
    when = scheduled_at.astimezone(dt.UTC)
    if when <= utcnow():
        raise ValidationFailed(
            "The scheduled time must be in the future.",
            errors=[{"field": "scheduled_at", "message": "must be in the future"}],
        )
    post = await get_post(session, workspace_id, post_id, lock=True)
    _require_status(post, EDITABLE, "scheduled")
    _check_ready(post)
    post.scheduled_at = when
    post.status = "scheduled"
    await session.flush()
    await _audit(session, workspace_id, user_id, "post.scheduled", post)
    return await get_post(session, workspace_id, post.id)


async def delete_post(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, post_id: uuid.UUID
) -> None:
    post = await get_post(session, workspace_id, post_id, lock=True)
    _require_status(post, EDITABLE, "deleted")
    _delete_objects_after_commit(session, [m.object_key for m in post.media])
    await PostRepository(session, workspace_id).delete(post)
    await AuditRepository(session, workspace_id).record(
        "post.deleted", user_id, {"post": str(post_id)}
    )


# ---------------------------------------------------------------- media
async def add_media(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    post_id: uuid.UUID,
    files: Sequence[UploadedFile],
) -> Post:
    if not files:
        raise ValidationFailed("No file was sent.")
    post = await get_post(session, workspace_id, post_id, lock=True)
    _require_status(post, EDITABLE, "changed")
    await _store_files(session, workspace_id, post, files)
    await _audit(session, workspace_id, user_id, "post.media_added", post)
    return await get_post(session, workspace_id, post.id)


async def remove_media(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    post_id: uuid.UUID,
    media_id: uuid.UUID,
) -> Post:
    post = await get_post(session, workspace_id, post_id, lock=True)
    _require_status(post, EDITABLE, "changed")
    asset = next((m for m in post.media if m.id == media_id), None)
    if asset is None:
        raise NotFound("File not found on this post.")
    post.media.remove(asset)
    _delete_objects_after_commit(session, [asset.object_key])
    await session.flush()
    await _audit(session, workspace_id, user_id, "post.media_removed", post)
    return await get_post(session, workspace_id, post.id)


# ---------------------------------------------------------------- publishing
async def publish_post(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, post_id: uuid.UUID
) -> Post:
    """Publish a draft or scheduled post now.

    This does not call any platform. It puts the post's targets in the outbox, in this
    same transaction, and returns the post as `queued`; the publishing pipeline does the
    rest, and the outcome appears on the post later."""
    post = await get_post(session, workspace_id, post_id, lock=True)
    _require_status(post, EDITABLE, "published")
    _check_ready(post)
    await queue_post(session, post)
    await _audit(session, workspace_id, user_id, "post.queued", post)
    return await get_post(session, workspace_id, post.id)


async def retry_post(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, post_id: uuid.UUID
) -> Post:
    """Send the failed targets of a failed post again, with a fresh attempt budget.
    Another workspace's post looks exactly like a missing one."""
    post = await get_post(session, workspace_id, post_id, lock=True)
    _require_status(post, ("failed", "partially_failed"), "retried")
    await requeue_failed(session, post)
    await _audit(session, workspace_id, user_id, "post.retried", post)
    return await get_post(session, workspace_id, post.id)


async def resolve_target(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    post_id: uuid.UUID,
    target_id: uuid.UUID,
    posted: bool,
) -> Post:
    """A person's answer for a target in `needs_review`, where the platform could not
    say whether the post went out: "yes, it is up" (recorded as published) or "no, it is
    not" (sent again, with a fresh attempt budget)."""
    post = await get_post(session, workspace_id, post_id, lock=True)
    target = next((t for t in post.targets if t.id == target_id), None)
    if target is None:
        raise NotFound("Target not found on this post.")
    if target.status != "needs_review":
        raise Conflict(f"A target that is {target.status} does not need a decision.")
    if posted:
        target.status, target.error, target.next_attempt_at = "published", None, None
        target.platform_post_id = "confirmed-by-a-person"
        apply_post_status(post)
        post.message = None if post.status != "published" else "Post published successfully."
    else:
        target.attempts_base = target.attempt_count
        target.error = None
        enqueue_target(session, post, target)
        apply_post_status(post)
    await session.flush()
    await AuditRepository(session, workspace_id).record(
        "post.target_resolved",
        user_id,
        {"post": str(post.id), "target": str(target.id), "posted": posted},
    )
    return await get_post(session, workspace_id, post.id)
