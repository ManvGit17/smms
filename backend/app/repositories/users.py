"""Repositories that are not workspace-scoped: users, memberships and refresh tokens.

A user exists outside any workspace, and a membership is what links them. Everything
else (accounts, posts, media, invitations) lives in `scoped.py`.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.models import RefreshToken, User, Workspace, WorkspaceMember


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(func.lower(User.email) == email.strip().lower())
        return (await self.session.scalars(stmt)).first()

    async def add(self, email: str, password_hash: bytes, name: str) -> User:
        user = User(email=email.strip().lower(), password_hash=password_hash, name=name.strip())
        self.session.add(user)
        await self.session.flush()
        return user

    async def membership(
        self, user_id: uuid.UUID, workspace_id: uuid.UUID
    ) -> WorkspaceMember | None:
        stmt = (
            select(WorkspaceMember)
            .where(WorkspaceMember.user_id == user_id, WorkspaceMember.workspace_id == workspace_id)
            .options(selectinload(WorkspaceMember.user), selectinload(WorkspaceMember.workspace))
            .execution_options(populate_existing=True)
        )
        return (await self.session.scalars(stmt)).first()

    async def memberships(self, user_id: uuid.UUID) -> list[WorkspaceMember]:
        """All of a user's workspaces, oldest first (the first is their personal one)."""
        stmt = (
            select(WorkspaceMember)
            .where(WorkspaceMember.user_id == user_id)
            .options(selectinload(WorkspaceMember.user), selectinload(WorkspaceMember.workspace))
            .order_by(WorkspaceMember.created_at, WorkspaceMember.workspace_id)
        )
        return list((await self.session.scalars(stmt)).all())

    async def create_workspace_for(self, user: User, name: str) -> Workspace:
        workspace = Workspace(name=name)
        workspace.members.append(WorkspaceMember(user=user, role="Admin"))
        self.session.add(workspace)
        await self.session.flush()
        return workspace


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(
        self,
        *,
        user_id: uuid.UUID,
        workspace_id: uuid.UUID,
        family_id: uuid.UUID,
        token_hash: str,
        expires_at: dt.datetime,
    ) -> RefreshToken:
        token = RefreshToken(
            user_id=user_id,
            workspace_id=workspace_id,
            family_id=family_id,
            token_hash=token_hash,
            expires_at=expires_at,
        )
        self.session.add(token)
        await self.session.flush()
        return token

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()  # two refreshes with one token must not both succeed
            .execution_options(populate_existing=True)
        )
        return (await self.session.scalars(stmt)).first()

    async def revoke_family(self, family_id: uuid.UUID, now: dt.datetime) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )

    async def revoke_all_for_user(self, user_id: uuid.UUID, now: dt.datetime) -> None:
        await self.session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
