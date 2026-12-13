"""Request and response bodies for /auth and /users."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from backend.app.schemas.common import Email, PersonName, Role, Schema, Token


class RegisterRequest(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=1024)
    name: PersonName


class EmailRequest(BaseModel):
    email: Email


class TokenRequest(BaseModel):
    token: Token


class LoginRequest(BaseModel):
    email: Email
    password: str = Field(min_length=1, max_length=1024)


class ResetPasswordRequest(BaseModel):
    token: Token
    new_password: str = Field(min_length=1, max_length=1024)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class SwitchWorkspaceRequest(BaseModel):
    workspace_id: uuid.UUID


class UserOut(Schema):
    id: uuid.UUID
    email: str
    name: str
    timezone: str
    email_verified: bool


class WorkspaceRef(Schema):
    id: uuid.UUID
    name: str
    role: Role


class SessionOut(Schema):
    """What a client needs after logging in or refreshing. The tokens themselves are in
    httpOnly cookies; `csrf_token` must be sent back in the `X-CSRF-Token` header on
    every POST, PUT, PATCH and DELETE."""

    user: UserOut
    workspace: WorkspaceRef
    csrf_token: str


class UserUpdate(BaseModel):
    name: PersonName | None = None
    timezone: str | None = Field(default=None, max_length=64)
