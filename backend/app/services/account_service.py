"""Connected social accounts, per workspace.

The OAuth step is simulated here; `oauth_service` holds the real flows.
"""

from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.errors import Conflict, NotFound, ValidationFailed
from backend.app.models import PLATFORMS, SocialAccount
from backend.app.repositories.scoped import AuditRepository, Page, SocialAccountRepository

CONNECTABLE_PLATFORMS = list(PLATFORMS)


def simulate_oauth_flow(platform: str, account_id: str) -> tuple[bool, str]:
    """Stand-in for an OAuth provider's answer."""
    if not account_id or not account_id.strip():
        return False, "Missing account identifier."
    aid = account_id.strip().lower()
    if "fail" in aid:
        return False, "OAuth provider rejected the authorization request."
    if len(aid) < 3:
        return False, "Account identifier is invalid or too short."
    return True, "OAuth handshake succeeded (simulated)."


async def accounts_page(
    session: AsyncSession, workspace_id: uuid.UUID, cursor: str | None, limit: int
) -> Page[SocialAccount]:
    return await SocialAccountRepository(session, workspace_id).page(cursor, limit)


async def connect_account(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    platform: str,
    account_id: str,
    display_name: str | None,
) -> SocialAccount:
    if platform not in CONNECTABLE_PLATFORMS:
        raise ValidationFailed(
            f"Unknown platform: {platform}.", errors=[{"field": "platform", "message": "unknown"}]
        )
    ok, message = simulate_oauth_flow(platform, account_id)
    if not ok:
        raise ValidationFailed(message, errors=[{"field": "account_id", "message": message}])
    try:
        async with session.begin_nested():
            account = await SocialAccountRepository(session, workspace_id).add(
                platform, account_id.strip(), (display_name or "").strip() or None, user_id
            )
    except IntegrityError as e:
        raise Conflict("This account is already connected.") from e
    await AuditRepository(session, workspace_id).record(
        "account.connected", user_id, {"platform": platform, "account_id": account.account_id}
    )
    return account


async def connect_many(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    platform: str,
    account_ids: list[str],
) -> tuple[list[SocialAccount], list[dict[str, str]]]:
    """Connect several accounts; one failing does not stop the others."""
    connected: list[SocialAccount] = []
    skipped: list[dict[str, str]] = []
    for account_id in dict.fromkeys(a.strip() for a in account_ids if a.strip()):
        try:
            connected.append(
                await connect_account(session, workspace_id, user_id, platform, account_id, None)
            )
        except (Conflict, ValidationFailed) as e:
            skipped.append({"account_id": account_id, "reason": e.detail})
    return connected, skipped


async def disconnect_account(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, account_id: uuid.UUID
) -> None:
    repo = SocialAccountRepository(session, workspace_id)
    account = await repo.get(account_id)
    if account is None:  # also what another workspace's id looks like
        raise NotFound("Account not found.")
    platform, external_id = account.platform, account.account_id
    await repo.delete(account)
    await AuditRepository(session, workspace_id).record(
        "account.disconnected", user_id, {"platform": platform, "account_id": external_id}
    )
