"""Workspaces, members, roles and invitations."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from backend.app.api.deps import PrincipalDep, SessionDep, require
from backend.app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT
from backend.app.core.permissions import Permission
from backend.app.core.principal import Principal
from backend.app.models import WorkspaceMember
from backend.app.schemas.auth import WorkspaceRef
from backend.app.schemas.common import Page, error_responses
from backend.app.schemas.workspaces import (
    AcceptInvitation,
    InvitationCreate,
    InvitationOut,
    MemberOut,
    RoleUpdate,
    WorkspaceSummary,
)
from backend.app.services import workspace_service

router = APIRouter(tags=["workspaces"])

Cursor = Annotated[str | None, Query(max_length=512, description="From a previous page.")]
Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]


def workspace_ref(member: WorkspaceMember) -> WorkspaceRef:
    return WorkspaceRef(
        id=member.workspace_id,
        name=member.workspace.name,
        role=member.role,
    )


def member_out(member: WorkspaceMember) -> MemberOut:
    return MemberOut(
        user_id=member.user_id,
        email=member.user.email,
        name=member.user.name,
        role=member.role,
        joined_at=member.created_at,
    )


@router.get(
    "/workspaces",
    response_model=Page[WorkspaceRef],
    summary="The workspaces you belong to",
    description="Short and bounded by what you belong to, so it is returned in one page.",
    responses=error_responses(401),
)
async def list_workspaces(principal: PrincipalDep, session: SessionDep) -> Page[WorkspaceRef]:
    members = await workspace_service.my_workspaces(session, principal.user_id)
    return Page[WorkspaceRef](items=[workspace_ref(m) for m in members], next_cursor=None)


@router.get(
    "/workspaces/current",
    response_model=WorkspaceRef,
    summary="The workspace you are working in",
    responses=error_responses(401),
)
async def get_current_workspace(principal: PrincipalDep, session: SessionDep) -> WorkspaceRef:
    return workspace_ref(await workspace_service.current_workspace(session, principal))


@router.get(
    "/workspaces/current/summary",
    response_model=WorkspaceSummary,
    summary="Counts for the dashboard",
    responses=error_responses(401, 403),
)
async def workspace_summary(
    principal: Annotated[Principal, require(Permission.VIEW_WORKSPACE)], session: SessionDep
) -> WorkspaceSummary:
    return WorkspaceSummary(**await workspace_service.summary(session, principal.workspace_id))


@router.get(
    "/workspaces/current/members",
    response_model=Page[MemberOut],
    summary="Members of the current workspace",
    responses=error_responses(401, 403, 422),
)
async def list_members(
    principal: Annotated[Principal, require(Permission.VIEW_WORKSPACE)],
    session: SessionDep,
    cursor: Cursor = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[MemberOut]:
    page = await workspace_service.members_page(session, principal.workspace_id, cursor, limit)
    return Page[MemberOut](items=[member_out(m) for m in page.items], next_cursor=page.next_cursor)


@router.patch(
    "/workspaces/current/members/{user_id}",
    response_model=MemberOut,
    summary="Change a member's role",
    responses=error_responses(401, 403, 404, 409, 422),
)
async def change_member_role(
    user_id: uuid.UUID,
    body: RoleUpdate,
    principal: Annotated[Principal, require(Permission.MANAGE_MEMBERS)],
    session: SessionDep,
) -> MemberOut:
    return member_out(await workspace_service.change_role(session, principal, user_id, body.role))


@router.delete(
    "/workspaces/current/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Remove a member",
    responses=error_responses(401, 403, 404, 409),
)
async def remove_member(
    user_id: uuid.UUID,
    principal: Annotated[Principal, require(Permission.MANAGE_MEMBERS)],
    session: SessionDep,
) -> Response:
    await workspace_service.remove_member(session, principal, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/workspaces/current/invitations",
    status_code=status.HTTP_201_CREATED,
    response_model=InvitationOut,
    summary="Invite someone by email",
    description="Sends a link that works once, for 7 days, and only for that address.",
    responses=error_responses(401, 403, 409, 422),
)
async def create_invitation(
    body: InvitationCreate,
    principal: Annotated[Principal, require(Permission.MANAGE_MEMBERS)],
    session: SessionDep,
) -> InvitationOut:
    invitation = await workspace_service.invite(session, principal, body.email, body.role)
    return InvitationOut.model_validate(invitation)


@router.get(
    "/workspaces/current/invitations",
    response_model=Page[InvitationOut],
    summary="Invitations that are still usable",
    responses=error_responses(401, 403),
)
async def list_invitations(
    principal: Annotated[Principal, require(Permission.MANAGE_MEMBERS)], session: SessionDep
) -> Page[InvitationOut]:
    pending = await workspace_service.pending_invitations(session, principal.workspace_id)
    return Page[InvitationOut](
        items=[InvitationOut.model_validate(i) for i in pending], next_cursor=None
    )


@router.delete(
    "/workspaces/current/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Cancel an invitation",
    responses=error_responses(401, 403, 404),
)
async def revoke_invitation(
    invitation_id: uuid.UUID,
    principal: Annotated[Principal, require(Permission.MANAGE_MEMBERS)],
    session: SessionDep,
) -> Response:
    await workspace_service.revoke_invitation(session, principal, invitation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/invitations/accept",
    response_model=WorkspaceRef,
    summary="Accept an invitation",
    description=(
        "You must be logged in as the invited address. You are added to the workspace "
        "with the invited role; use `PUT /auth/workspace` to switch to it."
    ),
    responses=error_responses(401, 403, 409, 422),
)
async def accept_invitation(
    body: AcceptInvitation, principal: PrincipalDep, session: SessionDep
) -> WorkspaceRef:
    joined = await workspace_service.accept_invitation(session, principal, body.token)
    for member in await workspace_service.my_workspaces(session, principal.user_id):
        if member.workspace_id == joined.workspace_id:
            return workspace_ref(member)
    raise AssertionError("the membership was just created")  # pragma: no cover
