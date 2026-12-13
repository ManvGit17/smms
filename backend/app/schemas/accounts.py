"""Request and response bodies for social accounts."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from backend.app.schemas.common import Platform, Schema

ExternalId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
AccountStatus = Literal["connected", "needs_reauth"]


class AccountOut(Schema):
    id: uuid.UUID
    platform: Platform
    account_id: str
    display_name: str | None
    status: AccountStatus = "connected"
    instance_url: str | None = None
    needs_reauth_reason: str | None = None
    created_at: dt.datetime


class OAuthStartOut(Schema):
    authorize_url: str
    state: str


class BlueskyConnectIn(BaseModel):
    handle: ExternalId
    app_password: Annotated[str, StringConstraints(min_length=4, max_length=255)]
    pds_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None


class AccountCreate(BaseModel):
    platform: Platform
    account_id: ExternalId
    display_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None
    ) = None


class BulkAccountCreate(BaseModel):
    platform: Platform
    account_ids: list[ExternalId] = Field(min_length=1, max_length=50)


class SkippedAccount(Schema):
    account_id: str
    reason: str


class BulkAccountResult(Schema):
    connected: list[AccountOut]
    skipped: list[SkippedAccount]
