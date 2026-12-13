"""Users, passwords, verification and profile.

Functions take an async SQLAlchemy session and flush but do not commit: the request (or
CLI command) owns the transaction, so a failed request changes nothing. Failures raise
the typed errors in `backend.app.core.errors`, with messages that are safe to show.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import uuid
from zoneinfo import available_timezones

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import security
from backend.app.core.errors import (
    EmailNotVerified,
    InvalidToken,
    Unauthorized,
    ValidationFailed,
)
from backend.app.core.settings import (
    RESET_LINK_MINUTES,
    VERIFY_LINK_HOURS,
    get_settings,
)
from backend.app.models import User, WorkspaceMember
from backend.app.repositories.scoped import AuditRepository
from backend.app.repositories.users import UserRepository
from backend.app.services import session_service
from backend.app.services.notifications import deliver_link

logger = logging.getLogger(__name__)

LOGIN_FAILED = "Invalid email or password."


def _secret() -> str:
    return get_settings().secret_key.get_secret_value()


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def check_new_password(password: str) -> None:
    problem = security.password_problem(password)
    if problem:
        raise ValidationFailed(problem, errors=[{"field": "password", "message": problem}])


async def _hash(password: str) -> bytes:
    # Argon2 is deliberately slow and memory-hungry; keep it off the event loop.
    return await asyncio.to_thread(security.hash_password, password)


async def _verify(password: str, stored: bytes | None) -> tuple[bool, bytes | None]:
    return await asyncio.to_thread(security.verify_and_upgrade, password, stored)


# ---------------------------------------------------------------- sign-up and verification
def _verification_token(email: str) -> str:
    return security.encode_token(
        _secret(), "verify", dt.timedelta(hours=VERIFY_LINK_HOURS), {"em": email}
    )


async def register(session: AsyncSession, email: str, password: str, name: str) -> None:
    """Create an unverified user and their personal workspace (they are its Admin).

    The caller always gets the same answer, whether or not the email was already
    registered, so this cannot be used to find out who has an account. The password is
    hashed in both cases so the two paths take about the same time.
    """
    check_new_password(password)
    password_hash = await _hash(password)
    users = UserRepository(session)
    if await users.get_by_email(email) is not None:
        logger.info("registration attempted for an address that already has an account")
        return
    try:
        async with session.begin_nested():
            user = await users.add(email, password_hash, name)
            workspace = await users.create_workspace_for(
                user, f"{user.name or user.email}'s workspace"
            )
            await AuditRepository(session, workspace.id).record("user.registered", user.id)
    except IntegrityError:
        return  # two sign-ups for one email at once: the unique index decided
    deliver_link("Email verification", user.email, "verify-email", _verification_token(user.email))


async def resend_verification(session: AsyncSession, email: str) -> None:
    """Always silent about whether the address exists."""
    user = await UserRepository(session).get_by_email(email)
    if user is not None and user.email_verified_at is None:
        deliver_link(
            "Email verification", user.email, "verify-email", _verification_token(user.email)
        )


async def verify_email(session: AsyncSession, token: str) -> None:
    claims = security.decode_token(_secret(), token, "verify")
    user = await UserRepository(session).get_by_email(claims["em"]) if claims else None
    if user is None:
        raise InvalidToken("This verification link is invalid or has expired.")
    if user.email_verified_at is None:  # opening the link twice is harmless
        user.email_verified_at = _now()
        await session.flush()
        member = await UserRepository(session).memberships(user.id)
        if member:
            await AuditRepository(session, member[0].workspace_id).record("user.verified", user.id)


# ---------------------------------------------------------------- login
async def login(
    session: AsyncSession, email: str, password: str
) -> tuple[session_service.IssuedSession, User, WorkspaceMember]:
    """Check credentials and start a session. Wrong password and unknown email give the
    same error and cost the same time. A correct password on an unverified account is
    told so, since only the owner could know the password."""
    users = UserRepository(session)
    user = await users.get_by_email(email)
    if user is None:
        await _verify(password, security.DUMMY_HASH)  # same work as a real check
        raise Unauthorized(LOGIN_FAILED)
    ok, upgraded = await _verify(password, user.password_hash)
    if not ok:
        raise Unauthorized(LOGIN_FAILED)
    if upgraded is not None:  # an old bcrypt hash: replace it with Argon2id now
        user.password_hash = upgraded
        await session.flush()
    if user.email_verified_at is None:
        raise EmailNotVerified("Please verify your email address first.")
    memberships = await users.memberships(user.id)
    if not memberships:
        raise Unauthorized(LOGIN_FAILED)
    member = memberships[0]
    issued = await session_service.start_session(session, user.id, member.workspace_id)
    await AuditRepository(session, member.workspace_id).record("user.login", user.id)
    return issued, user, member


# ---------------------------------------------------------------- password reset and change
async def request_password_reset(session: AsyncSession, email: str) -> None:
    """Send a reset link if the account exists. The caller's answer never depends on it."""
    user = await UserRepository(session).get_by_email(email)
    if user is None:
        return
    token = security.encode_token(
        _secret(),
        "reset",
        dt.timedelta(minutes=RESET_LINK_MINUTES),
        {"em": user.email, "fp": security.password_fingerprint(user.password_hash)},
    )
    deliver_link("Password reset", user.email, "reset-password", token)


async def reset_password(session: AsyncSession, token: str, new_password: str) -> None:
    """Second half of the reset. The link holds a fingerprint of the password hash at
    the time it was issued, so it stops working the moment the password changes (single
    use) without a table of used links."""
    claims = security.decode_token(_secret(), token, "reset")
    user = await UserRepository(session).get_by_email(claims["em"]) if claims else None
    if (
        claims is None
        or user is None
        or not security.fingerprint_matches(claims["fp"], user.password_hash)
    ):
        raise InvalidToken("This reset link is invalid, already used, or has expired.")
    check_new_password(new_password)
    user.password_hash = await _hash(new_password)
    if user.email_verified_at is None:  # following the emailed link proves the address
        user.email_verified_at = _now()
    await session_service.end_all_sessions(session, user.id)
    await session.flush()
    memberships = await UserRepository(session).memberships(user.id)
    if memberships:
        await AuditRepository(session, memberships[0].workspace_id).record(
            "user.password_reset", user.id
        )


async def change_password(
    session: AsyncSession, user_id: uuid.UUID, current_password: str, new_password: str
) -> None:
    """Logged-in change: needs the current password. Ends every session, so everyone
    (including a thief with an old session) must log in again."""
    user = await UserRepository(session).get(user_id)
    if user is None:
        raise Unauthorized("Please log in again.")
    ok, _ = await _verify(current_password, user.password_hash)
    if not ok:
        raise ValidationFailed(
            "Current password is incorrect.",
            errors=[{"field": "current_password", "message": "incorrect"}],
        )
    check_new_password(new_password)
    user.password_hash = await _hash(new_password)
    await session_service.end_all_sessions(session, user.id)
    await session.flush()
    memberships = await UserRepository(session).memberships(user.id)
    if memberships:
        await AuditRepository(session, memberships[0].workspace_id).record(
            "user.password_changed", user.id
        )


# ---------------------------------------------------------------- profile
def valid_timezone(name: str) -> bool:
    return name in available_timezones()


async def update_profile(
    session: AsyncSession, user_id: uuid.UUID, name: str | None, timezone: str | None
) -> User:
    user = await UserRepository(session).get(user_id)
    if user is None:
        raise Unauthorized("Please log in again.")
    if timezone is not None:
        if not valid_timezone(timezone):
            raise ValidationFailed(
                "Unknown time zone.", errors=[{"field": "timezone", "message": "unknown"}]
            )
        user.timezone = timezone
    if name is not None:
        user.name = name.strip()
    await session.flush()
    return user
