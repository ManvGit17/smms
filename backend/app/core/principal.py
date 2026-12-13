"""The authenticated caller, as seen by routes and services."""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class Principal:
    """Who is calling and in which workspace. Built on every request from the signed
    access token plus a database lookup, so the role is always current."""

    user_id: uuid.UUID
    workspace_id: uuid.UUID
    role: str
    email: str
    name: str
    timezone: str
    access_jti: str
