"""Redis: the connection, a token bucket for platform rate limits, and a shared sliding
window for API rate limits.

Both algorithms are Lua scripts, which Redis runs atomically, so two processes can never
both take the last token or both slip under a limit. Time comes from Redis itself, not
from the callers, so processes with slightly different clocks agree.
"""

from __future__ import annotations

import redis.asyncio as aioredis

from backend.app.core.settings import get_settings

_client: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    global _client
    if _client is None:
        _client = aioredis.from_url(get_settings().redis_url, decode_responses=True)
    return _client


def set_redis(client: aioredis.Redis | None) -> None:
    """Replace the connection (tests)."""
    global _client
    _client = client


async def close_redis() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
    _client = None


# KEYS[1] bucket. ARGV: capacity, refill tokens per second.
# Returns {1, 0} when a token was taken, or {0, milliseconds until one is available}.
_TOKEN_BUCKET = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local data = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then tokens = capacity; ts = now end
tokens = math.min(capacity, tokens + (math.max(0, now - ts) / 1000.0) * rate)
local allowed, retry = 0, 0
if tokens >= 1 then
  tokens = tokens - 1
  allowed = 1
else
  retry = math.ceil((1 - tokens) / rate * 1000)
end
redis.call('HSET', KEYS[1], 'tokens', tostring(tokens), 'ts', now)
redis.call('PEXPIRE', KEYS[1], math.ceil(capacity / rate * 1000) * 2 + 1000)
return {allowed, retry}
"""

# KEYS[1] window. ARGV: window seconds, limit.
# Returns {1, 0} when counted, or {0, seconds until the oldest hit leaves the window}.
_SLIDING_WINDOW = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local window = tonumber(ARGV[1]) * 1000
local limit = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - window)
local n = redis.call('ZCARD', KEYS[1])
if n >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  return {0, math.ceil((tonumber(oldest[2]) + window - now) / 1000)}
end
redis.call('ZADD', KEYS[1], now, now .. '-' .. redis.call('INCR', KEYS[1] .. ':n'))
redis.call('PEXPIRE', KEYS[1], window)
redis.call('PEXPIRE', KEYS[1] .. ':n', window)
return {1, 0}
"""


class TokenBucket:
    """A bucket per (platform, account): up to `capacity` posts in a burst, refilled at
    `refill_per_second`. An empty bucket means "defer", never "wait"."""

    def __init__(self, client: aioredis.Redis, capacity: int, refill_per_second: float) -> None:
        self._client = client
        self._capacity = capacity
        self._rate = refill_per_second
        self._script = client.register_script(_TOKEN_BUCKET)

    async def take(self, platform: str, account_key: str) -> tuple[bool, float]:
        """(allowed, seconds to wait before trying again)."""
        allowed, retry_ms = await self._script(
            keys=[f"smms:bucket:{platform}:{account_key}"], args=[self._capacity, self._rate]
        )
        return bool(allowed), retry_ms / 1000.0


class SlidingWindow:
    """At most `limit` hits per `window_seconds` for a key, shared by every API process."""

    def __init__(self, client: aioredis.Redis) -> None:
        self._script = client.register_script(_SLIDING_WINDOW)

    async def hit(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        allowed, retry = await self._script(keys=[f"smms:rl:{key}"], args=[window_seconds, limit])
        return bool(allowed), int(retry)
