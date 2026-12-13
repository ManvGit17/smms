"""Request and response bodies for workspaces, members and invitations."""

from __future__ import annotations

import datetime as dt
import uuid

from pydantic import BaseModel

from backend.app.schemas.common import Email, Role, Schema, Token


class MemberOut(Schema):
    user_id: uuid.UUID
    email: str
    name: str
    role: Role
    joined_at: dt.datetime


class RoleUpdate(BaseModel):
    role: Role


class InvitationCreate(BaseModel):
    email: Email
    role: Role


class InvitationOut(Schema):
    id: uuid.UUID
    email: str
    role: Role
    expires_at: dt.datetime
    created_at: dt.datetime


class AcceptInvitation(BaseModel):
    token: Token


class WorkspaceSummary(Schema):
    drafts: int
    scheduled: int
    published: int
    failed: int
    accounts: int
