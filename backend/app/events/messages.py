"""Messages that travel through Kafka, and the names of the topics.

Every message is a versioned Pydantic model serialised as JSON. `schema_version` is
checked on the way in: a message this code does not understand is reported as
`UnreadableMessage` so the consumer can dead-letter it instead of crashing or, worse,
guessing. New optional fields may be added without changing the version (unknown fields
are ignored); anything else is a new version.

Every message that concerns one target carries the idempotency key
`<post_id>:<social_account_id>`.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from backend.app.core.settings import get_settings

SUPPORTED_VERSIONS = frozenset({1})
CURRENT_VERSION = 1

# succeeded / failed_transient / failed_permanent: the platform gave a definite answer.
# ambiguous: a timeout or an unexpected error, so the post may or may not exist; the next
#   attempt reconciles before sending.
# needs_review: reconciliation could not be done, so a person decides.
# deferred: the account's rate limit was empty, so nothing was sent.
Outcome = Literal[
    "succeeded",
    "failed_transient",
    "failed_permanent",
    "ambiguous",
    "needs_review",
    "deferred",
]


@dataclass(frozen=True)
class Topics:
    requested: str
    result: str
    dlq: str
    metrics: str

    @classmethod
    def from_settings(cls) -> Topics:
        prefix = get_settings().topic_prefix
        return cls(
            requested=f"{prefix}.publish.requested",
            result=f"{prefix}.publish.result",
            dlq=f"{prefix}.publish.dlq",
            metrics=f"{prefix}.analytics.metrics",
        )

    def with_partitions(self) -> dict[str, int]:
        """Topic name -> partitions. A few per topic: publish volume is capped by the
        platforms' own limits, not by Kafka."""
        return {self.requested: 3, self.result: 3, self.dlq: 1, self.metrics: 1}


def idempotency_key(post_id: uuid.UUID, social_account_id: uuid.UUID) -> str:
    return f"{post_id}:{social_account_id}"


class Event(BaseModel):
    model_config = ConfigDict(extra="ignore")
    schema_version: int = CURRENT_VERSION

    def to_bytes(self) -> bytes:
        return self.model_dump_json().encode()


class PublishRequested(Event):
    """Work that is ready now: send this target. Carries ids only; the worker reads the
    current content from the database, which stays the single source of truth."""

    idempotency_key: str
    workspace_id: uuid.UUID
    post_id: uuid.UUID
    target_id: uuid.UUID
    social_account_id: uuid.UUID
    platform: str
    attempt_no: int  # the number this attempt will have


class PublishResult(Event):
    """What happened to one attempt. Applied to the database by the result consumer."""

    idempotency_key: str
    workspace_id: uuid.UUID
    post_id: uuid.UUID
    target_id: uuid.UUID
    attempt_id: uuid.UUID | None = None  # None for a deferral: nothing was attempted
    attempt_no: int
    outcome: Outcome
    platform_post_id: str | None = None
    platform_url: str | None = None
    error: str | None = None
    retry_after_seconds: int | None = None  # for failed_transient and deferred


class PublishDeadLettered(Event):
    """A message that could not be processed, or a target that ran out of attempts."""

    idempotency_key: str | None = None
    post_id: uuid.UUID | None = None
    target_id: uuid.UUID | None = None
    reason: str
    detail: str | None = None


class MetricSnapshot(Event):
    """Analytics numbers for one platform post, produced by the metrics collector."""

    platform_post_id: str
    collected_at: dt.datetime
    metrics: dict[str, int]  # keys: likes, comments, shares, reach (and any future ones)


class UnreadableMessage(Exception):
    """A Kafka message that is not valid JSON, has an unsupported version, or does not
    match its model."""


def parse[T: Event](model: type[T], raw: bytes | None) -> T:
    try:
        data = json.loads(raw or b"")
    except (ValueError, UnicodeDecodeError) as e:
        raise UnreadableMessage(f"not JSON: {e}") from e
    if not isinstance(data, dict):
        raise UnreadableMessage("not a JSON object")
    version = data.get("schema_version")
    if version not in SUPPORTED_VERSIONS:
        raise UnreadableMessage(f"unsupported schema_version {version!r}")
    try:
        return model.model_validate(data)
    except ValidationError as e:
        raise UnreadableMessage(f"does not match {model.__name__}: {e.error_count()} errors") from e
