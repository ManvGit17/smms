"""Request and response bodies for posts and media."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from backend.app.models import Post
from backend.app.schemas.common import Platform, PostStatus, Schema, TargetStatus

Title = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Content = Annotated[str, StringConstraints(max_length=10_000)]


class PostCreate(BaseModel):
    title: Title = ""
    content: Content = ""
    account_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class PostUpdate(BaseModel):
    title: Title | None = None
    content: Content | None = None
    account_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)


class ScheduleRequest(BaseModel):
    """`scheduled_at` must carry a UTC offset, e.g. 2026-12-01T10:00:00+05:30."""

    scheduled_at: AwareDatetime


class TargetOut(Schema):
    id: uuid.UUID
    social_account_id: uuid.UUID
    platform: Platform
    display_name: str | None
    status: TargetStatus
    error: str | None
    attempt_count: int
    next_attempt_at: dt.datetime | None  # when a waiting target will be tried again
    platform_post_id: str | None
    platform_url: str | None = None


class ResolveRequest(BaseModel):
    """A person's answer for a target in `needs_review`: did the platform really post it?"""

    posted: bool


class MediaOut(Schema):
    id: uuid.UUID
    filename: str
    mime: str
    size_bytes: int
    url: str


class PostOut(Schema):
    id: uuid.UUID
    title: str
    content: str
    status: PostStatus
    scheduled_at: dt.datetime | None
    published_at: dt.datetime | None
    message: str | None
    targets: list[TargetOut]
    media: list[MediaOut]
    created_at: dt.datetime
    updated_at: dt.datetime

    @classmethod
    def from_post(cls, post: Post) -> PostOut:
        return cls(
            id=post.id,
            title=post.title,
            content=post.content,
            status=post.status,
            scheduled_at=post.scheduled_at,
            published_at=post.published_at,
            message=post.message,
            targets=[
                TargetOut(
                    id=t.id,
                    social_account_id=t.social_account_id,
                    platform=t.social_account.platform,
                    display_name=t.social_account.display_name,
                    status=t.status,
                    error=t.error,
                    attempt_count=t.attempt_count,
                    next_attempt_at=t.next_attempt_at,
                    platform_post_id=t.platform_post_id,
                    platform_url=t.platform_url,
                )
                for t in post.targets
            ],
            media=[
                MediaOut(
                    id=m.id,
                    filename=m.original_filename,
                    mime=m.mime,
                    size_bytes=m.size_bytes,
                    url=f"/api/v1/media/{m.id}",
                )
                for m in post.media
            ],
            created_at=post.created_at,
            updated_at=post.updated_at,
        )
