"""Background token refresher: renews expiring OAuth/session tokens ahead of expiry.

    uv run python -m backend.app.workers.refresher

When a platform reports that access was revoked, marks the account `needs_reauth`
instead of crashing or looping on invalid credentials.
"""

from __future__ import annotations

import asyncio
import logging

from backend.app.core import db
from backend.app.core.settings import get_settings
from backend.app.services.oauth_service import refresh_expiring_tokens
from backend.app.workers.common import run_worker, sleep_or_stop

logger = logging.getLogger("smms.refresher")


async def run(stop: asyncio.Event) -> None:
    interval = get_settings().token_refresh_interval_seconds
    logger.info("token refresher started (every %.1fs)", interval)
    while not stop.is_set():
        try:
            async with db.get_session_factory()() as session:
                counts = await refresh_expiring_tokens(session)
                await session.commit()
            if any(counts.values()):
                logger.info("token refresh pass: %s", counts)
        except Exception:
            logger.exception("token refresh pass failed")
        await sleep_or_stop(stop, interval)
    logger.info("token refresher stopped")


def main() -> None:
    run_worker(run)


if __name__ == "__main__":
    main()
