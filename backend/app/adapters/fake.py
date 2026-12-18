"""A fake social platform for development and tests. No randomness anywhere.

How it behaves is decided by the account's id (the "account identifier" given when
connecting it) and the attempt number, so a demo or a test needs no side channel:

| Account id starts with   | Behaviour                                                         |
|--------------------------|-------------------------------------------------------------------|
| anything else            | publishes successfully                                            |
| `fake-transient-N`       | fails transiently on attempts 1..N, then succeeds                 |
| `fake-perm-N`            | fails permanently on attempts 1..N, then succeeds                 |
| `fake-always-transient`  | always fails transiently                                          |
| `fake-always-perm`       | always fails permanently                                          |
| `fake-slow-S`            | takes S seconds, then succeeds (to kill a worker mid-call)        |
| `fake-crash-after`       | accepts the post, then the worker dies before recording it (try 1)|
| `fake-crash-before`      | the worker dies before the platform got anything (try 1)          |
| `fake-crash-unreachable` | like `fake-crash-after`, and the platform cannot be asked after   |
| `fake-limited`           | the platform itself allows only 2 posts per 60 s per account      |

The "remote" platform keeps its posts in Redis, so they survive a worker being killed:
that is what lets the reconcile path be tested for real. By default it does **not**
de-duplicate on the idempotency token, so a duplicate post is visible; the pipeline must
prevent it by reconciling, not rely on the platform.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import re
import time
import uuid
from collections.abc import Sequence
from typing import Any

import redis.asyncio as aioredis

from backend.app.adapters.base import (
    PermanentPlatformError,
    PublishedPost,
    PublishRequest,
    RateLimited,
    ReconcileUnavailable,
    TransientPlatformError,
)

LIMITED_POSTS = 2
LIMITED_WINDOW_SECONDS = 60


class SimulatedWorkerCrash(BaseException):
    """Raised to imitate the worker process dying. A BaseException on purpose: ordinary
    `except Exception` handlers must not catch it, exactly as they could not catch a
    killed process."""


def _number(account_id: str, prefix: str) -> int | None:
    match = re.fullmatch(rf"{re.escape(prefix)}-(\d+)", account_id)
    return int(match.group(1)) if match else None


class FakePlatform:
    """The remote side: what the platform has actually published, in Redis."""

    def __init__(self, client: aioredis.Redis, honour_idempotency_token: bool = False) -> None:
        self._client = client
        self._honour_token = honour_idempotency_token

    @staticmethod
    def _key(account_id: str) -> str:
        return f"smms:fake:posts:{account_id}"

    async def accept(self, request: PublishRequest) -> PublishedPost:
        key = self._key(request.account_id)
        if self._honour_token:
            for raw in await self._client.hvals(key):
                if json.loads(raw)["token"] == request.idempotency_token:
                    return PublishedPost(json.loads(raw)["id"])
        post_id = f"fake-{uuid.uuid4().hex[:12]}"
        record = {
            "id": post_id,
            "token": request.idempotency_token,
            "fingerprint": request.fingerprint,
            "at": time.time(),
        }
        await self._client.hset(key, post_id, json.dumps(record))
        return PublishedPost(post_id, f"https://fake.example/{request.account_id}/{post_id}")

    async def posts(self, account_id: str) -> list[dict[str, Any]]:
        """Everything the platform has published for an account (for tests and scripts)."""
        return [json.loads(v) for v in await self._client.hvals(self._key(account_id))]

    async def find(
        self, account_id: str, fingerprint: str, since: dt.datetime
    ) -> PublishedPost | None:
        for record in await self.posts(account_id):
            if record["fingerprint"] == fingerprint and float(record["at"]) >= since.timestamp():
                return PublishedPost(str(record["id"]))
        return None

    async def clear(self, account_id: str) -> None:
        await self._client.delete(self._key(account_id))

    async def check_limit(self, account_id: str) -> None:
        """The platform's own limit, for `fake-limited` accounts."""
        key = f"smms:fake:limit:{account_id}"
        now = time.time()
        await self._client.zremrangebyscore(key, 0, now - LIMITED_WINDOW_SECONDS)
        if await self._client.zcard(key) >= LIMITED_POSTS:
            oldest = float((await self._client.zrange(key, 0, 0, withscores=True))[0][1])
            raise RateLimited(
                "The platform says: too many posts.", int(oldest + LIMITED_WINDOW_SECONDS - now) + 1
            )
        await self._client.zadd(key, {f"{now}-{uuid.uuid4().hex[:6]}": now})
        await self._client.expire(key, LIMITED_WINDOW_SECONDS)


class FakeAdapter:
    def __init__(self, platform: FakePlatform) -> None:
        self.platform = platform

    async def publish(self, request: PublishRequest) -> PublishedPost:
        account, attempt = request.account_id, request.attempt_no

        if account == "fake-always-perm":
            raise PermanentPlatformError("The platform rejected the content (simulated).")
        if account == "fake-always-transient":
            raise TransientPlatformError("The platform is unavailable (simulated).")
        if (n := _number(account, "fake-perm")) is not None and attempt <= n:
            raise PermanentPlatformError(f"Access was revoked (simulated, attempt {attempt}).")
        if (n := _number(account, "fake-transient")) is not None and attempt <= n:
            raise TransientPlatformError(
                f"The platform is unavailable (simulated, attempt {attempt})."
            )
        if account == "fake-crash-before" and attempt == 1:
            raise SimulatedWorkerCrash("worker died before the platform was reached")
        if (seconds := _number(account, "fake-slow")) is not None:
            await asyncio.sleep(seconds)
        if account == "fake-limited":
            await self.platform.check_limit(account)

        published = await self.platform.accept(request)

        if account in ("fake-crash-after", "fake-crash-unreachable") and attempt == 1:
            raise SimulatedWorkerCrash("worker died after the platform accepted the post")
        return published

    async def find_recent(
        self, account_id: str, fingerprint: str, since: dt.datetime
    ) -> PublishedPost | None:
        if account_id == "fake-crash-unreachable":
            raise ReconcileUnavailable("The platform cannot be asked (simulated).")
        return await self.platform.find(account_id, fingerprint, since)

    async def refresh_token(self, account_id: str) -> None:
        return None  # nothing to refresh on a fake

    async def fetch_metrics(self, platform_post_id: str) -> dict[str, int]:
        """Deterministic metrics seeded from `platform_post_id`, growing gently by UTC day."""
        digest = hashlib.sha256(platform_post_id.encode()).digest()
        seed = int.from_bytes(digest[:8], "big")
        reach = 1000 + (seed % 49000)
        likes = int(reach * (0.02 + ((seed >> 4) & 0xFF) / 1000.0))
        comments = int(likes * (0.10 + ((seed >> 8) & 0xFF) / 2000.0))
        shares = int(likes * (0.05 + ((seed >> 12) & 0xFF) / 3000.0))
        return {
            "reach": reach,
            "likes": likes,
            "comments": comments,
            "shares": shares,
        }

    async def fetch_metrics_batch(
        self, platform_post_ids: Sequence[str]
    ) -> dict[str, dict[str, int]]:
        return {ppid: await self.fetch_metrics(ppid) for ppid in platform_post_ids}
