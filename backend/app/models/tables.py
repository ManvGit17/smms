"""All database tables.

Rules used throughout:
- every timestamp is `timestamptz` and holds UTC; conversion to a user's time zone
  happens only where times are shown or read from forms;
- data belongs to a *workspace*, not to a user: a user is a member of one or more
  workspaces, with a role in each;
- emails are stored lower-case and are unique.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.models.base import Base, created_at_col, updated_at_col, uuid_pk

ROLES = ("Admin", "Creator", "Analyst", "Client")
PLATFORMS = ("Facebook", "Twitter", "Instagram", "LinkedIn", "Mastodon", "Bluesky")
ACCOUNT_STATUSES = ("connected", "needs_reauth")
POST_STATUSES = (
    "draft",
    "scheduled",
    "queued",
    "publishing",
    "published",
    "partially_failed",
    "failed",
    "needs_review",
)
# pending: not sent yet. queued: in the outbox / on Kafka. publishing: a worker is on it.
# waiting: delayed by a retry back-off or a rate limit. needs_review: we cannot tell
# whether the platform posted it, so a person must look.
TARGET_STATUSES = (
    "pending",
    "queued",
    "publishing",
    "waiting",
    "published",
    "failed",
    "needs_review",
)
# deferred: the account's rate limit was empty, so nothing was sent (not a real try).
ATTEMPT_STATES = (
    "publishing",
    "succeeded",
    "failed_transient",
    "failed_permanent",
    "unknown",
    "deferred",
)


def _enum(values: tuple[str, ...], name: str) -> Enum:
    # Stored as text with a CHECK constraint (not a PostgreSQL enum type), so a later
    # migration can add a value without the awkward ALTER TYPE.
    return Enum(*values, name=name, native_enum=False, create_constraint=True, length=24)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (Index("uq_users_email_lower", func.lower(text("email")), unique=True),)

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(255))
    password_hash: Mapped[bytes] = mapped_column(LargeBinary)
    name: Mapped[str] = mapped_column(String(255), default="")
    timezone: Mapped[str] = mapped_column(String(64), server_default="UTC")
    email_verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = created_at_col()
    updated_at: Mapped[dt.datetime] = updated_at_col()

    memberships: Mapped[list[WorkspaceMember]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[dt.datetime] = created_at_col()

    members: Mapped[list[WorkspaceMember]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(_enum(ROLES, "member_role"))
    created_at: Mapped[dt.datetime] = created_at_col()

    workspace: Mapped[Workspace] = relationship(back_populates="members")
    user: Mapped[User] = relationship(back_populates="memberships")

    __table_args__ = (Index("ix_workspace_members_user_id", "user_id"),)


class SocialAccount(Base):
    __tablename__ = "social_accounts"
    __table_args__ = (
        UniqueConstraint("workspace_id", "platform", "account_id", name="uq_social_accounts_ws"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    platform: Mapped[str] = mapped_column(_enum(PLATFORMS, "platform"))
    account_id: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(
        _enum(ACCOUNT_STATUSES, "account_status"),
        server_default="connected",
        default="connected",
    )
    instance_url: Mapped[str | None] = mapped_column(String(255))
    needs_reauth_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[dt.datetime] = created_at_col()

    oauth_token: Mapped[OAuthToken | None] = relationship(
        back_populates="social_account", cascade="all, delete-orphan", uselist=False
    )


class OAuthToken(Base):
    """Encrypted OAuth / session tokens for one connected social account.

    Stored separately from `social_accounts` and never included in API responses or logs.
    """

    __tablename__ = "oauth_tokens"

    id: Mapped[uuid.UUID] = uuid_pk()
    social_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("social_accounts.id", ondelete="CASCADE"), unique=True
    )
    key_id: Mapped[str] = mapped_column(String(64))
    wrapped_dek: Mapped[bytes] = mapped_column(LargeBinary)
    access_ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    refresh_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[dt.datetime] = updated_at_col()

    social_account: Mapped[SocialAccount] = relationship(back_populates="oauth_token")


class Post(Base):
    """One post: a draft, a scheduled post, or one that has been published (or failed)."""

    __tablename__ = "posts"
    __table_args__ = (Index("ix_posts_workspace_status", "workspace_id", "status"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    title: Mapped[str] = mapped_column(String(255), default="")
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(_enum(POST_STATUSES, "post_status"))
    scheduled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = created_at_col()
    updated_at: Mapped[dt.datetime] = updated_at_col()

    targets: Mapped[list[PostTarget]] = relationship(
        back_populates="post", cascade="all, delete-orphan", order_by="PostTarget.id"
    )
    media: Mapped[list[MediaAsset]] = relationship(
        back_populates="post", cascade="all, delete-orphan", order_by="MediaAsset.position"
    )


class PostTarget(Base):
    """One post going to one social account. The scheduler reads attempt_count,
    next_attempt_at and the last attempt to decide what to send and when."""

    __tablename__ = "post_targets"
    __table_args__ = (
        UniqueConstraint("post_id", "social_account_id", name="uq_post_targets_post"),
        Index("ix_post_targets_due", "next_attempt_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    post_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"))
    social_account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("social_accounts.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(_enum(TARGET_STATUSES, "target_status"), default="pending")
    platform_post_id: Mapped[str | None] = mapped_column(String(255))
    platform_url: Mapped[str | None] = mapped_column(String(512))
    error: Mapped[str | None] = mapped_column(Text)
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    # The retry budget ("give up after N attempts") counts from here: a manual retry sets
    # it to attempt_count, so a person's retry gets a fresh budget.
    attempts_base: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    next_attempt_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_id: Mapped[uuid.UUID | None] = mapped_column()
    last_attempt_state: Mapped[str | None] = mapped_column(String(24))

    post: Mapped[Post] = relationship(back_populates="targets")
    social_account: Mapped[SocialAccount] = relationship()


class MediaAsset(Base):
    """An uploaded file. The bytes live in object storage under `object_key`."""

    __tablename__ = "media_assets"
    __table_args__ = (CheckConstraint("size_bytes >= 0", name="size_nonnegative"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    post_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("posts.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    object_key: Mapped[str] = mapped_column(String(255), unique=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = created_at_col()

    post: Mapped[Post | None] = relationship(back_populates="media")


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workspaces.id", ondelete="SET NULL"), index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[dt.datetime] = created_at_col()


class RefreshToken(Base):
    """One refresh token, stored only as a SHA-256 hash.

    Tokens form a *family*: each login starts one, and each refresh replaces the token
    with a new one in the same family. Presenting a token that was already replaced means
    it was copied, so the whole family is revoked.
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = (Index("ix_refresh_tokens_family_id", "family_id"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    family_id: Mapped[uuid.UUID] = mapped_column()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = created_at_col()


class Invitation(Base):
    """An invitation to join a workspace with a role. The emailed link carries only this
    row's id in a signed token; the row says whether it is still usable."""

    __tablename__ = "invitations"

    id: Mapped[uuid.UUID] = uuid_pk()
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(_enum(ROLES, "invitation_role"))
    invited_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[dt.datetime] = created_at_col()


class PublishAttempt(Base):
    """One try at sending one target to its platform.

    Written (and committed) *before* the platform is called, in state `publishing`. If the
    worker then dies, the row is still `publishing`: that is how a crash is recognised,
    and why the next worker reconciles with the platform instead of simply re-sending.
    """

    __tablename__ = "publish_attempts"
    __table_args__ = (
        UniqueConstraint("target_id", "number", name="uq_publish_attempts_target_number"),
        Index("ix_publish_attempts_state_started", "state", "started_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    target_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("post_targets.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(_enum(ATTEMPT_STATES, "attempt_state"))
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    platform_post_id: Mapped[str | None] = mapped_column(String(255))


class PostMetricSnapshot(Base):
    """One metrics snapshot for one platform post, collected at a point in time.

    Partitioned by month on `collected_at` (`RANGE (collected_at)`). PostgreSQL requires
    the partition key to be part of the primary key and any unique constraint.
    """

    __tablename__ = "post_metrics"
    __table_args__ = (
        UniqueConstraint("platform_post_id", "collected_at", name="uq_post_metrics_ppid_at"),
        Index("ix_post_metrics_ppid_at", "platform_post_id", "collected_at"),
        {"postgresql_partition_by": "RANGE (collected_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, server_default=text("uuidv7()"))
    collected_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    platform_post_id: Mapped[str] = mapped_column(String(255), index=True)
    likes: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    comments: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    shares: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    reach: Mapped[int] = mapped_column(Integer, server_default="0", default=0)


class PostMetricDaily(Base):
    """Daily rollup per platform_post_id (UTC date), maintained by the metrics consumer."""

    __tablename__ = "post_metrics_daily"
    __table_args__ = (
        UniqueConstraint("platform_post_id", "metric_date", name="uq_post_metrics_daily_ppid_date"),
        Index("ix_post_metrics_daily_ppid_date", "platform_post_id", "metric_date"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    platform_post_id: Mapped[str] = mapped_column(String(255), index=True)
    metric_date: Mapped[dt.date] = mapped_column(Date)
    likes: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    comments: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    shares: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    reach: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    snapshot_count: Mapped[int] = mapped_column(Integer, server_default="1", default=1)
    updated_at: Mapped[dt.datetime] = updated_at_col()


class OutboxMessage(Base):
    """A message waiting to be sent to Kafka.

    Rows are written in the same database transaction as the change that makes them
    necessary, so a post can never be marked queued without its message existing. A relay
    sends them and marks them sent; if it dies in between, the message is sent twice,
    which every consumer is written to tolerate (at-least-once delivery).
    """

    __tablename__ = "outbox"
    __table_args__ = (Index("ix_outbox_unsent", "id", postgresql_where=text("sent_at IS NULL")),)

    id: Mapped[uuid.UUID] = uuid_pk()
    topic: Mapped[str] = mapped_column(String(128))
    key: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[dt.datetime] = created_at_col()
    sent_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
