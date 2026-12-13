"""Sign-up, login, sessions and passwords."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, status

from backend.app.api.deps import (
    REFRESH_COOKIE,
    SESSION_COOKIES,
    PrincipalDep,
    SessionDep,
    clear_session_cookies,
    client_ip,
    set_session_cookies,
)
from backend.app.core import security
from backend.app.core.errors import NotFound, Unauthorized
from backend.app.core.ratelimit import limiter
from backend.app.core.settings import get_settings
from backend.app.models import User, WorkspaceMember
from backend.app.repositories.users import UserRepository
from backend.app.schemas.auth import (
    ChangePasswordRequest,
    EmailRequest,
    LoginRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SessionOut,
    SwitchWorkspaceRequest,
    TokenRequest,
    UserOut,
    WorkspaceRef,
)
from backend.app.schemas.common import Message, error_responses
from backend.app.services import auth_service, session_service

router = APIRouter(prefix="/auth", tags=["auth"])

SAME_ANSWER = "If that is possible, an email is on its way."


def user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        name=user.name,
        timezone=user.timezone,
        email_verified=user.email_verified_at is not None,
    )


def session_out(user: User, member: WorkspaceMember, csrf_token: str) -> SessionOut:
    return SessionOut(
        user=user_out(user),
        workspace=WorkspaceRef(
            id=member.workspace_id,
            name=member.workspace.name,
            role=member.role,
        ),
        csrf_token=csrf_token,
    )


@router.post(
    "/register",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Message,
    summary="Sign up",
    description=(
        "Creates an account and a personal workspace (you are its Admin) and sends a "
        "verification link. The answer is the same whether or not the email was already "
        "registered, so this cannot be used to find out who has an account."
    ),
    responses=error_responses(422, 429),
)
async def register(body: RegisterRequest, request: Request, session: SessionDep) -> Message:
    await limiter.hit(f"register:{client_ip(request)}", 5, 3600)
    await auth_service.register(session, body.email, body.password, body.name)
    return Message(message=SAME_ANSWER)


@router.post(
    "/verify-email",
    response_model=Message,
    summary="Verify an email address with the emailed link's token",
    responses=error_responses(422, 429),
)
async def verify_email(body: TokenRequest, request: Request, session: SessionDep) -> Message:
    await limiter.hit(f"verify:{client_ip(request)}", 20, 900)
    await auth_service.verify_email(session, body.token)
    return Message(message="Your email address is verified. You can log in.")


@router.post(
    "/resend-verification",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Message,
    summary="Send the verification link again",
    responses=error_responses(422, 429),
)
async def resend_verification(body: EmailRequest, request: Request, session: SessionDep) -> Message:
    await limiter.hit(f"resend:{client_ip(request)}", 5, 900)
    await auth_service.resend_verification(session, body.email)
    return Message(message=SAME_ANSWER)


@router.post(
    "/login",
    response_model=SessionOut,
    summary="Log in",
    description="Sets the session cookies. Keep `csrf_token` and send it as `X-CSRF-Token`.",
    responses=error_responses(401, 403, 422, 429),
)
async def login(
    body: LoginRequest, request: Request, response: Response, session: SessionDep
) -> SessionOut:
    await limiter.hit(f"login-ip:{client_ip(request)}", 10, 60)
    await limiter.hit(f"login-email:{body.email}", 5, 60)  # one account cannot be brute-forced
    issued, user, member = await auth_service.login(session, body.email, body.password)
    set_session_cookies(response, issued)
    return session_out(user, member, issued.csrf_token)


@router.post(
    "/refresh",
    response_model=SessionOut,
    summary="Replace the session tokens before they expire",
    description=(
        "Uses the refresh cookie and issues a new pair. Using a refresh token twice "
        "revokes the whole login, on the assumption that it was copied."
    ),
    responses=error_responses(401, 429),
)
async def refresh(request: Request, response: Response, session: SessionDep) -> SessionOut:
    await limiter.hit(f"refresh:{client_ip(request)}", 30, 60)
    try:
        issued = await session_service.rotate(session, request.cookies.get(REFRESH_COOKIE))
    except Unauthorized as e:
        e.clear_cookies = list(SESSION_COOKIES)  # a dead session: remove the dead cookies
        raise
    member = await UserRepository(session).membership(issued.user_id, issued.workspace_id)
    assert member is not None  # rotate() checked it
    set_session_cookies(response, issued)
    return session_out(member.user, member, issued.csrf_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Log out",
    description="Revokes this login's refresh token (and every token in its family).",
)
async def logout(request: Request, session: SessionDep) -> Response:
    await session_service.end_session(session, request.cookies.get(REFRESH_COOKIE))
    out = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(out)
    return out


@router.get(
    "/session",
    response_model=SessionOut,
    summary="Who am I, and what is my CSRF token?",
    description="Lets a page recover the CSRF token after a reload.",
    responses=error_responses(401),
)
async def current_session(principal: PrincipalDep, session: SessionDep) -> SessionOut:
    member = await UserRepository(session).membership(principal.user_id, principal.workspace_id)
    assert member is not None
    secret = get_settings().secret_key.get_secret_value()
    return session_out(member.user, member, security.csrf_token_for(secret, principal.access_jti))


@router.put(
    "/workspace",
    response_model=SessionOut,
    summary="Switch to another workspace you belong to",
    responses=error_responses(401, 403, 404),
)
async def switch_workspace(
    body: SwitchWorkspaceRequest,
    request: Request,
    response: Response,
    principal: PrincipalDep,
    session: SessionDep,
) -> SessionOut:
    member = await UserRepository(session).membership(principal.user_id, body.workspace_id)
    if member is None:
        raise NotFound("Workspace not found.")
    issued = await session_service.rotate(
        session, request.cookies.get(REFRESH_COOKIE), body.workspace_id
    )
    set_session_cookies(response, issued)
    return session_out(member.user, member, issued.csrf_token)


@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Message,
    summary="Email a password reset link",
    responses=error_responses(422, 429),
)
async def forgot_password(body: EmailRequest, request: Request, session: SessionDep) -> Message:
    await limiter.hit(f"forgot:{client_ip(request)}", 5, 900)
    await auth_service.request_password_reset(session, body.email)
    return Message(message=SAME_ANSWER)


@router.post(
    "/reset-password",
    response_model=Message,
    summary="Set a new password with the emailed link's token",
    description="Works once: a link stops working as soon as the password has changed.",
    responses=error_responses(422, 429),
)
async def reset_password(
    body: ResetPasswordRequest, request: Request, session: SessionDep
) -> Message:
    await limiter.hit(f"reset:{client_ip(request)}", 10, 900)
    await auth_service.reset_password(session, body.token, body.new_password)
    return Message(message="Your password has been reset. Please log in.")


@router.post(
    "/change-password",
    response_model=Message,
    summary="Change your password",
    description="Ends every session, including this one: log in again afterwards.",
    responses=error_responses(401, 403, 422),
)
async def change_password(
    body: ChangePasswordRequest, response: Response, principal: PrincipalDep, session: SessionDep
) -> Message:
    await auth_service.change_password(
        session, principal.user_id, body.current_password, body.new_password
    )
    clear_session_cookies(response)
    return Message(message="Password changed. Please log in again.")
