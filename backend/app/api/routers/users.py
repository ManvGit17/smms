"""The logged-in user's own profile."""

from __future__ import annotations

from fastapi import APIRouter

from backend.app.api.deps import PrincipalDep, SessionDep
from backend.app.api.routers.auth import user_out
from backend.app.core.errors import Unauthorized
from backend.app.repositories.users import UserRepository
from backend.app.schemas.auth import UserOut, UserUpdate
from backend.app.schemas.common import error_responses
from backend.app.services import auth_service

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserOut, summary="Your profile", responses=error_responses(401))
async def get_me(principal: PrincipalDep, session: SessionDep) -> UserOut:
    user = await UserRepository(session).get(principal.user_id)
    if user is None:
        raise Unauthorized("Please log in.")
    return user_out(user)


@router.patch(
    "/me",
    response_model=UserOut,
    summary="Change your name or time zone",
    description="The time zone is used by clients to show times; stored times are always UTC.",
    responses=error_responses(401, 403, 422),
)
async def update_me(body: UserUpdate, principal: PrincipalDep, session: SessionDep) -> UserOut:
    user = await auth_service.update_profile(session, principal.user_id, body.name, body.timezone)
    return user_out(user)
