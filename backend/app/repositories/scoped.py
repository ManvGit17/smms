"""Workspace-scoped repositories (async).

Every repository is constructed with a workspace id, and every query starts from
`_select()`, which already filters on it. A route or service therefore cannot read or
change another workspace's rows by forgetting a `WHERE`: there is no unscoped query to
call. Looking up an id that belongs to another workspace returns None, exactly like an
id that does not exist.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Select, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.core.pagination import decode_cursor, encode_cursor
from backend.app.models import (
    AuditLog,
    Invitation,
    MediaAsset,
    Post,
    PostTarget,
    SocialAccount,
    User,
    WorkspaceMember,
)


@dataclass
class Page[T]:
    items: list[T] = field(default_factory=list)
    next_cursor: str | None = None


async def fetch_page[T](
    session: AsyncSession,
    stmt: Select[T],
    model: Any,
    *,
    time_attr: str,
    id_attr: str = "id",
    sort: str,
    descending: bool,
    cursor: str | None,
    limit: int,
) -> Page[T]:
    """One page of `stmt`, ordered by (time column, id) with the id as tie-breaker.

    Fetches limit+1 rows: the extra row only tells us whether another page exists."""
    time_col, id_col = getattr(model, time_attr), getattr(model, id_attr)
    if cursor:
        value, row_id = decode_cursor(cursor, sort)
        point = tuple_(time_col, id_col)
        stmt = stmt.where(
            point < tuple_(value, row_id) if descending else point > tuple_(value, row_id)
        )
    order = (time_col.desc(), id_col.desc()) if descending else (time_col.asc(), id_col.asc())
    rows = list((await session.scalars(stmt.order_by(*order).limit(limit + 1))).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = encode_cursor(sort, getattr(last, time_attr), getattr(last, id_attr))
    return Page(rows, next_cursor)


class _Scoped:
    def __init__(self, session: AsyncSession, workspace_id: uuid.UUID) -> None:
        self.session = session
        self.workspace_id = workspace_id


class SocialAccountRepository(_Scoped):
    def _select(self) -> Select[SocialAccount]:
        return select(SocialAccount).where(SocialAccount.workspace_id == self.workspace_id)

    async def page(self, cursor: str | None, limit: int) -> Page[SocialAccount]:
        return await fetch_page(
            self.session, self._select(), SocialAccount,
            time_attr="created_at", sort="created_desc", descending=True,
            cursor=cursor, limit=limit,
        )  # fmt: skip

    async def get(self, account_id: uuid.UUID) -> SocialAccount | None:
        return (
            await self.session.scalars(self._select().where(SocialAccount.id == account_id))
        ).first()

    async def get_many(self, ids: Sequence[uuid.UUID]) -> list[SocialAccount]:
        if not ids:
            return []
        stmt = self._select().where(SocialAccount.id.in_(ids))
        return list((await self.session.scalars(stmt)).all())

    async def count(self) -> int:
        return len((await self.session.scalars(self._select())).all())

    async def add(
        self, platform: str, account_id: str, display_name: str | None, created_by: uuid.UUID | None
    ) -> SocialAccount:
        account = SocialAccount(
            workspace_id=self.workspace_id,
            platform=platform,
            account_id=account_id,
            display_name=display_name,
            created_by=created_by,
        )
        self.session.add(account)
        await self.session.flush()
        return account

    async def delete(self, account: SocialAccount) -> None:
        await self.session.delete(account)
        await self.session.flush()


class PostRepository(_Scoped):
    def _select(self) -> Select[Post]:
        return (
            select(Post)
            .where(Post.workspace_id == self.workspace_id)
            .options(
                selectinload(Post.targets).selectinload(PostTarget.social_account),
                selectinload(Post.media),
            )
        )

    async def get(self, post_id: uuid.UUID, *, lock: bool = False) -> Post | None:
        """One post. With `lock=True` its row is locked until the transaction ends, so a
        change to it cannot interleave with the scheduler picking it up."""
        stmt = self._select().where(Post.id == post_id).execution_options(populate_existing=True)
        if lock:
            stmt = stmt.with_for_update(of=Post)
        return (await self.session.scalars(stmt)).first()

    async def page(
        self, statuses: Sequence[str], sort: str, cursor: str | None, limit: int
    ) -> Page[Post]:
        stmt = self._select().where(Post.status.in_(statuses))
        if sort == "scheduled_asc":
            stmt = stmt.where(Post.scheduled_at.is_not(None))
            return await fetch_page(
                self.session, stmt, Post, time_attr="scheduled_at", sort=sort,
                descending=False, cursor=cursor, limit=limit,
            )  # fmt: skip
        return await fetch_page(
            self.session, stmt, Post, time_attr="created_at", sort="created_desc",
            descending=True, cursor=cursor, limit=limit,
        )  # fmt: skip

    async def count(self, statuses: Sequence[str]) -> int:
        stmt = select(Post.id).where(
            Post.workspace_id == self.workspace_id, Post.status.in_(statuses)
        )
        return len((await self.session.scalars(stmt)).all())

    async def add(
        self,
        *,
        created_by: uuid.UUID | None,
        title: str,
        content: str,
        status: str,
        accounts: Sequence[SocialAccount],
        scheduled_at: dt.datetime | None = None,
        published_at: dt.datetime | None = None,
        message: str | None = None,
    ) -> Post:
        post = Post(
            workspace_id=self.workspace_id,
            created_by=created_by,
            title=title,
            content=content,
            status=status,
            scheduled_at=scheduled_at,
            published_at=published_at,
            message=message,
        )
        post.targets = [PostTarget(social_account=a) for a in accounts]
        post.media = []
        self.session.add(post)
        await self.session.flush()
        return post

    async def set_accounts(self, post: Post, accounts: Sequence[SocialAccount]) -> None:
        wanted = {a.id: a for a in accounts}
        post.targets = [t for t in post.targets if t.social_account_id in wanted]
        have = {t.social_account_id for t in post.targets}
        for account_id, account in wanted.items():
            if account_id not in have:
                post.targets.append(PostTarget(social_account=account))
        await self.session.flush()

    async def delete(self, post: Post) -> None:
        await self.session.delete(post)
        await self.session.flush()


class MediaRepository(_Scoped):
    def _select(self) -> Select[MediaAsset]:
        return select(MediaAsset).where(MediaAsset.workspace_id == self.workspace_id)

    async def get(self, asset_id: uuid.UUID) -> MediaAsset | None:
        return (await self.session.scalars(self._select().where(MediaAsset.id == asset_id))).first()

    async def add(
        self, *, post: Post, object_key: str, original_filename: str, mime: str, size_bytes: int
    ) -> MediaAsset:
        asset = MediaAsset(
            workspace_id=self.workspace_id,
            post_id=post.id,
            position=len(post.media),
            object_key=object_key,
            original_filename=original_filename,
            mime=mime,
            size_bytes=size_bytes,
        )
        post.media.append(asset)
        await self.session.flush()
        return asset


class MemberRepository(_Scoped):
    def _select(self) -> Select[WorkspaceMember]:
        return (
            select(WorkspaceMember)
            .where(WorkspaceMember.workspace_id == self.workspace_id)
            .options(selectinload(WorkspaceMember.user))
        )

    async def page(self, cursor: str | None, limit: int) -> Page[WorkspaceMember]:
        return await fetch_page(
            self.session, self._select(), WorkspaceMember, time_attr="created_at",
            id_attr="user_id", sort="created_desc", descending=True, cursor=cursor, limit=limit,
        )  # fmt: skip

    async def get(self, user_id: uuid.UUID) -> WorkspaceMember | None:
        stmt = self._select().where(WorkspaceMember.user_id == user_id)
        return (await self.session.scalars(stmt)).first()

    async def get_by_email(self, email: str) -> WorkspaceMember | None:
        stmt = (
            self._select()
            .join(User, User.id == WorkspaceMember.user_id)
            .where(User.email == email.lower())
        )
        return (await self.session.scalars(stmt)).first()

    async def count_with_role(self, role: str) -> int:
        stmt = select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == self.workspace_id, WorkspaceMember.role == role
        )
        return len((await self.session.scalars(stmt)).all())

    async def add(self, user_id: uuid.UUID, role: str) -> WorkspaceMember:
        member = WorkspaceMember(workspace_id=self.workspace_id, user_id=user_id, role=role)
        self.session.add(member)
        await self.session.flush()
        await self.session.refresh(member, attribute_names=["user"])
        return member

    async def remove(self, member: WorkspaceMember) -> None:
        await self.session.delete(member)
        await self.session.flush()


class InvitationRepository(_Scoped):
    def _select(self) -> Select[Invitation]:
        return select(Invitation).where(Invitation.workspace_id == self.workspace_id)

    async def get(self, invitation_id: uuid.UUID) -> Invitation | None:
        stmt = self._select().where(Invitation.id == invitation_id)
        return (await self.session.scalars(stmt)).first()

    async def pending(self, now: dt.datetime) -> list[Invitation]:
        stmt = self._select().where(
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > now,
        ).order_by(Invitation.created_at.desc(), Invitation.id.desc())  # fmt: skip
        return list((await self.session.scalars(stmt)).all())

    async def add(
        self, email: str, role: str, invited_by: uuid.UUID | None, expires_at: dt.datetime
    ) -> Invitation:
        invitation = Invitation(
            workspace_id=self.workspace_id,
            email=email.lower(),
            role=role,
            invited_by=invited_by,
            expires_at=expires_at,
        )
        self.session.add(invitation)
        await self.session.flush()
        return invitation


class AuditRepository(_Scoped):
    async def record(
        self, action: str, user_id: uuid.UUID | None, details: dict[str, Any] | None = None
    ) -> AuditLog:
        entry = AuditLog(
            workspace_id=self.workspace_id, user_id=user_id, action=action, details=details or {}
        )
        self.session.add(entry)
        await self.session.flush()
        return entry
