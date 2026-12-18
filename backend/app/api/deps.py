"""Dependencies shared by the routers: the database session, the current user, CSRF and
permission checks."""

from __future__ import annotations

import hmac
import uuid
from typing import Annotated, Any

from fastapi import Depends, Request, Response
from fastapi.security import APIKeyCookie, APIKeyHeader
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import security
from backend.app.core.db import get_session
from backend.app.core.errors import Forbidden, Unauthorized
from backend.app.core.permissions import Permission, has_permission
from backend.app.core.principal import Principal
from backend.app.core.settings import (
    ACCESS_TOKEN_MINUTES,
    REFRESH_TOKEN_DAYS,
    get_settings,
)
from backend.app.repositories.users import UserRepository
from backend.app.services.session_service import IssuedSession

ACCESS_COOKIE = "smms_access"
REFRESH_COOKIE = "smms_refresh"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# scope="function": commit before the response is sent, so a client that acts on the answer at
# once finds what it was just told about.
SessionDep = Annotated[AsyncSession, Depends(get_session, scope="function")]

# These two objects only describe the authentication scheme in the OpenAPI document, so
# /docs can show an "Authorize" box. The checks themselves are in `get_principal`.
_cookie_scheme = APIKeyCookie(name=ACCESS_COOKIE, auto_error=False, scheme_name="cookieAuth")
_csrf_scheme = APIKeyHeader(name=CSRF_HEADER, auto_error=False, scheme_name="csrfHeader")


def set_session_cookies(response: Response, issued: IssuedSession) -> None:
    """Put the session in cookies: tokens are httpOnly (JavaScript cannot read them);
    the CSRF token is also returned in the response body, which is how a page gets it."""
    secure = get_settings().cookie_secure
    response.set_cookie(
        ACCESS_COOKIE, issued.access_token, max_age=ACCESS_TOKEN_MINUTES * 60,
        httponly=True, secure=secure, samesite="lax", path="/api",
    )  # fmt: skip
    response.set_cookie(
        # Only sent to the auth endpoints, and never on cross-site requests.
        REFRESH_COOKIE, issued.refresh_token, max_age=REFRESH_TOKEN_DAYS * 86400,
        httponly=True, secure=secure, samesite="strict", path="/api/v1/auth",
    )  # fmt: skip


def clear_session_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/api")
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")


SESSION_COOKIES = ((ACCESS_COOKIE, "/api"), (REFRESH_COOKIE, "/api/v1/auth"))


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


async def get_principal(
    request: Request,
    session: SessionDep,
    _cookie: Annotated[str | None, Depends(_cookie_scheme)] = None,
    _csrf: Annotated[str | None, Depends(_csrf_scheme)] = None,
) -> Principal:
    """The logged-in caller. Checks, in order: a valid unexpired access token; that the
    user still belongs to the workspace in it, with their *current* role (so a demotion
    or removal takes effect at once); a verified email; and, for requests that change
    anything, the CSRF token."""
    secret = get_settings().secret_key.get_secret_value()
    token = request.cookies.get(ACCESS_COOKIE)
    claims = security.decode_token(secret, token, "access") if token else None
    if claims is None:
        raise Unauthorized("Please log in.")
    try:
        user_id, workspace_id = uuid.UUID(claims["sub"]), uuid.UUID(claims["wid"])
    except (KeyError, ValueError) as e:
        raise Unauthorized("Please log in.") from e

    if request.method not in SAFE_METHODS:
        expected = security.csrf_token_for(secret, claims["jti"])
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent, expected):
            raise Forbidden(f"Missing or invalid {CSRF_HEADER} header.")

    member = await UserRepository(session).membership(user_id, workspace_id)
    if member is None or member.user.email_verified_at is None:
        raise Unauthorized("Please log in.")
    user = member.user
    return Principal(
        user_id=user.id,
        workspace_id=workspace_id,
        role=member.role,
        email=user.email,
        name=user.name,
        timezone=user.timezone,
        access_jti=claims["jti"],
    )


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require(permission: Permission) -> Any:
    """A dependency, for use as `Annotated[Principal, require(Permission.X)]`, that lets
    the request through only if the caller's role in the current workspace has
    `permission` (see core/permissions.py)."""

    async def check(principal: PrincipalDep) -> Principal:
        if not has_permission(principal.role, permission):
            raise Forbidden(f"Your role ({principal.role}) cannot do this.")
        return principal

    return Depends(check)
