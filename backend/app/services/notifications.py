"""Delivery of links that would be emailed (verification, password reset, invitations).

There is no mail server yet, so nothing is sent. In development the link is written to
the log so the flow can be completed by hand; anywhere else it is never written out,
because these links grant access. A real mail transport replaces `deliver_link` later;
callers will not change.
"""

from __future__ import annotations

import logging

from backend.app.core.settings import get_settings

logger = logging.getLogger(__name__)


def deliver_link(kind: str, email: str, path: str, token: str) -> None:
    settings = get_settings()
    if settings.is_development:
        link = f"{settings.public_url.rstrip('/')}/{path}?token={token}"
        logger.warning("DEV ONLY: %s link for %s: %s", kind, email, link)
    else:
        logger.info("%s requested; no mail transport is configured.", kind)
