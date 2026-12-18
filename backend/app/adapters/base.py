"""The contract between the publishing pipeline and a social platform.

The pipeline only ever talks to a `PlatformAdapter`. The fake is in
`fake.py`; the real ones sit behind the same four methods. Adapters turn
whatever a platform says into the three kinds of failure the pipeline understands:

- `TransientPlatformError`: try again later (network trouble, 5xx, a rate limit);
- `PermanentPlatformError`: trying again cannot help (access revoked, content rejected);
- `ReconcileUnavailable`: from `find_recent` only: "I cannot tell whether it was posted".
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class PlatformError(Exception):
    """Base for everything an adapter raises on purpose."""


class TransientPlatformError(PlatformError):
    def __init__(self, message: str, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class RateLimited(TransientPlatformError):
    """The platform itself said "slow down"."""


class PermanentPlatformError(PlatformError):
    pass


class ReconcileUnavailable(PlatformError):
    """`find_recent` could not get an answer. Never treated as "not found": a duplicate
    public post cannot be taken back, so an unanswered question means a person decides."""


@dataclass(frozen=True)
class PublishRequest:
    account_id: str  # the platform's own id for the account
    platform: str
    content: str
    media_keys: tuple[str, ...]
    attempt_no: int
    # The target's id. Sent as the platform's own idempotency/client token where it has one.
    idempotency_token: str
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.account_id, self.content, self.media_keys)


@dataclass(frozen=True)
class PublishedPost:
    platform_post_id: str
    url: str | None = None


def fingerprint(account_id: str, content: str, media_keys: tuple[str, ...] | list[str]) -> str:
    """What `find_recent` matches on: the same text and files, for the same account."""
    material = "\n".join([account_id, content, *media_keys])
    return hashlib.sha256(material.encode()).hexdigest()[:32]


class PlatformAdapter(Protocol):
    async def publish(self, request: PublishRequest) -> PublishedPost:
        """Send the post. Raises TransientPlatformError or PermanentPlatformError."""
        ...

    async def find_recent(
        self, account_id: str, fingerprint: str, since: dt.datetime
    ) -> PublishedPost | None:
        """Is there already a post from this account matching `fingerprint`, made at or
        after `since`? Returns it, or None if there is not. Raises ReconcileUnavailable if
        the platform cannot be asked."""
        ...

    async def refresh_token(self, account_id: str) -> None:
        """Renew the account's access token (real adapters)."""
        ...

    async def fetch_metrics(self, platform_post_id: str) -> dict[str, int]:
        """Reach, likes and so on for one post."""
        ...


@runtime_checkable
class BatchMetricsAdapter(Protocol):
    """Optional extension for platforms that support batch metric fetches."""

    async def fetch_metrics_batch(
        self, platform_post_ids: Sequence[str]
    ) -> dict[str, dict[str, int]]:
        """Fetch metrics for multiple posts in one call."""
        ...
