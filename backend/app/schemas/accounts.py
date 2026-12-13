"""Request and response bodies for social accounts."""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from backend.app.schemas.common import Platform, Schema

ExternalId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class AccountOut(Schema):
    id: uuid.UUID
    platform: Platform
    account_id: str
    display_name: str | None
    created_at: dt.datetime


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
