"""Request and response schemas for voice transcription and AI composer adaptation."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import Field

from backend.app.schemas.common import Platform, Schema


class TranscriptionConfigOut(Schema):
    provider: Literal["browser", "whisper", "fake"]
    server_upload_enabled: bool
    max_audio_bytes: int
    max_audio_seconds: int
    privacy_note: str
    ai_adapt_enabled: bool


class TranscriptionJobOut(Schema):
    job_id: uuid.UUID
    status: Literal["pending", "ready", "failed"]
    provider: str
    transcript: str | None = None
    error: str | None = None


class AdaptRequest(Schema):
    transcript: str = Field(min_length=1, max_length=20000)
    platforms: list[Platform] = Field(min_length=1, max_length=4)
    media_count: int = Field(default=0, ge=0, le=10)


class PlatformVariantOut(Schema):
    platform: Platform
    content: str
    ai_generated: bool = True
    ready_to_schedule: bool
    rule_issues: list[str] = []


class AdaptResponse(Schema):
    variants: list[PlatformVariantOut]
    auto_published: bool = False
