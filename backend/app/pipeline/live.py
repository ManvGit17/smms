"""Telling browsers that a post changed, so a page can update without a refresh.

The result consumer writes the outcome to Postgres (the truth) and then publishes a short
notice on a Redis channel per workspace. Every API instance subscribes for the browsers
connected to it (`GET /events`). Redis pub/sub is "fire and forget": a notice may be missed
(a browser reconnects, Redis restarts), so a page treats a notice as "re-fetch this", never
as the data itself, and also re-fetches when it reconnects.
"""

from __future__ import annotations

import json
import logging
import uuid

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)


def channel(workspace_id: uuid.UUID) -> str:
    return f"smms:live:{workspace_id}"


async def notify_post_changed(
    client: aioredis.Redis, workspace_id: uuid.UUID, post_id: uuid.UUID, status: str
) -> None:
    """Best effort: a failure here must never fail the work that was already committed."""
    try:
        await client.publish(
            channel(workspace_id),
            json.dumps({"type": "post.changed", "post_id": str(post_id), "status": status}),
        )
    except Exception:
        logger.warning("could not publish a live update", exc_info=True)
