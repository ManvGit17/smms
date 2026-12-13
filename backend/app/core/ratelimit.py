"""A sliding-window rate limiter for the API, with two backends.

`memory` keeps the counts in this process: fine for one process, reset on restart, and not
shared between processes. `redis` (setting `SMMS_RATE_LIMIT_BACKEND=redis`) keeps them in
Redis, so every API process counts the same hits and a restart forgets nothing.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque

from backend.app.core.errors import TooManyRequests
from backend.app.core.redis import SlidingWindow, get_redis
from backend.app.core.settings import get_settings


class RateLimiter:
    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        # None means "follow the setting"; tests set True or False explicitly.
        self.enabled: bool | None = None

    async def hit(self, key: str, limit: int, window_seconds: int) -> None:
        """Count one attempt for `key`; raise TooManyRequests if it is over the limit."""
        settings = get_settings()
        enabled = settings.rate_limit_enabled if self.enabled is None else self.enabled
        if not enabled:
            return
        if settings.rate_limit_backend == "redis":
            allowed, retry_after = await SlidingWindow(get_redis()).hit(key, limit, window_seconds)
            if not allowed:
                raise TooManyRequests(retry_after)
            return
        now = time.monotonic()
        events = self._events[key]
        while events and now - events[0] >= window_seconds:
            events.popleft()
        if len(events) >= limit:
            raise TooManyRequests(int(window_seconds - (now - events[0])) + 1)
        events.append(now)

    def reset(self) -> None:
        self._events.clear()


limiter = RateLimiter()
