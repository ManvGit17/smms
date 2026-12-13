"""Login sessions: a short-lived access token plus a rotating refresh token.

- The access token is a signed JWT (10 minutes). It says who the caller is and which
  workspace they are working in; it is checked against the database on every request.
- The refresh token is random, opaque, lasts 14 days, and is stored only as a hash.
  Each use replaces it with a new one in the same *family*. If a token that was already
  replaced is presented again, someone copied it: the whole family is revoked, which logs
  both the thief and the real user out.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import security
from backend.app.core.errors import Unauthorized
from backend.app.core.settings import ACCESS_TOKEN_MINUTES, REFRESH_TOKEN_DAYS, get_settings
from backend.app.repositories.users import RefreshTokenRepository, UserRepository

# Two requests carrying the same refresh token within this many seconds are almost
# certainly one browser refreshing twice at once (two tabs), not a thief. The second is
# refused, but the login is left alone.
REUSE_GRACE_SECONDS = 10


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass(frozen=True)
class IssuedSession:
    access_token: str
    refresh_token: str
    csrf_token: str
    user_id: uuid.UUID
    workspace_id: uuid.UUID


def _access_token(user_id: uuid.UUID, workspace_id: uuid.UUID) -> tuple[str, str]:
    """(token, csrf token bound to it)"""
    secret = get_settings().secret_key.get_secret_value()
    token = security.encode_token(
        secret,
        "access",
        dt.timedelta(minutes=ACCESS_TOKEN_MINUTES),
        {"sub": str(user_id), "wid": str(workspace_id)},
    )
    claims = security.decode_token(secret, token, "access")
    assert claims is not None  # we just made it
    return token, security.csrf_token_for(secret, claims["jti"])


async def start_session(
    session: AsyncSession,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    family_id: uuid.UUID | None = None,
) -> IssuedSession:
    """Create a refresh token (a new family, or the next one in `family_id`) and a
    matching access token."""
    raw = security.new_opaque_token()
    await RefreshTokenRepository(session).add(
        user_id=user_id,
        workspace_id=workspace_id,
        family_id=family_id or uuid.uuid4(),
        token_hash=security.hash_opaque_token(raw),
        expires_at=_now() + dt.timedelta(days=REFRESH_TOKEN_DAYS),
    )
    access, csrf = _access_token(user_id, workspace_id)
    return IssuedSession(access, raw, csrf, user_id, workspace_id)


async def rotate(
    session: AsyncSession, raw_refresh: str | None, workspace_id: uuid.UUID | None = None
) -> IssuedSession:
    """Exchange a refresh token for a new pair. Optionally move to another workspace
    (the caller has already checked the user belongs to it)."""
    if not raw_refresh:
        raise Unauthorized("Please log in again.")
    tokens = RefreshTokenRepository(session)
    row = await tokens.get_by_hash(security.hash_opaque_token(raw_refresh))
    if row is None or row.revoked_at is not None:
        raise Unauthorized("Please log in again.")
    now = _now()
    if row.used_at is not None:
        if (now - row.used_at).total_seconds() <= REUSE_GRACE_SECONDS:
            raise Unauthorized("Please try again.")  # a simultaneous refresh: not an attack
        # An already-replaced token came back long after: it was copied. Revoke the whole
        # family. Committed here because the caller is about to raise, which would roll back.
        await tokens.revoke_family(row.family_id, now)
        await session.commit()
        raise Unauthorized("Please log in again.")
    if row.expires_at <= now:
        raise Unauthorized("Please log in again.")

    target_workspace = workspace_id or row.workspace_id
    membership = await UserRepository(session).membership(row.user_id, target_workspace)
    if membership is None or membership.user.email_verified_at is None:
        await tokens.revoke_family(row.family_id, now)
        await session.commit()
        raise Unauthorized("Please log in again.")

    row.used_at = now
    await session.flush()
    return await start_session(session, row.user_id, target_workspace, row.family_id)


async def end_session(session: AsyncSession, raw_refresh: str | None) -> None:
    """Log out: revoke the token's whole family. Unknown tokens are ignored."""
    if not raw_refresh:
        return
    tokens = RefreshTokenRepository(session)
    row = await tokens.get_by_hash(security.hash_opaque_token(raw_refresh))
    if row is not None:
        await tokens.revoke_family(row.family_id, _now())


async def end_all_sessions(session: AsyncSession, user_id: uuid.UUID) -> None:
    await RefreshTokenRepository(session).revoke_all_for_user(user_id, _now())
