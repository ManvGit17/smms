"""Workspaces, members, roles and invitations.

Who may call these is decided by the route (the permission table); the rules about what
is allowed to happen live here.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core import security
from backend.app.core.errors import Conflict, Forbidden, InvalidToken, NotFound, ValidationFailed
from backend.app.core.principal import Principal
from backend.app.core.settings import INVITE_LINK_DAYS, get_settings
from backend.app.models import ROLES, Invitation, WorkspaceMember
from backend.app.repositories.scoped import (
    AuditRepository,
    InvitationRepository,
    MemberRepository,
    Page,
    PostRepository,
    SocialAccountRepository,
)
from backend.app.repositories.users import UserRepository
from backend.app.services.notifications import deliver_link


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def check_role(role: str) -> None:
    if role not in ROLES:
        raise ValidationFailed(
            f"Invalid role: {role}.", errors=[{"field": "role", "message": "unknown role"}]
        )


async def my_workspaces(session: AsyncSession, user_id: uuid.UUID) -> list[WorkspaceMember]:
    return await UserRepository(session).memberships(user_id)


async def current_workspace(session: AsyncSession, principal: Principal) -> WorkspaceMember:
    member = await UserRepository(session).membership(principal.user_id, principal.workspace_id)
    if member is None:  # cannot happen for an authenticated principal
        raise NotFound("Workspace not found.")
    return member


async def summary(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, int]:
    posts = PostRepository(session, workspace_id)
    return {
        "drafts": await posts.count(["draft"]),
        "scheduled": await posts.count(["scheduled", "queued", "publishing"]),
        "published": await posts.count(["published"]),
        "failed": await posts.count(["failed", "partially_failed"]),
        "accounts": await SocialAccountRepository(session, workspace_id).count(),
    }


# ---------------------------------------------------------------- members
async def members_page(
    session: AsyncSession, workspace_id: uuid.UUID, cursor: str | None, limit: int
) -> Page[WorkspaceMember]:
    return await MemberRepository(session, workspace_id).page(cursor, limit)


async def change_role(
    session: AsyncSession, principal: Principal, target_user_id: uuid.UUID, new_role: str
) -> WorkspaceMember:
    """Only Admins may (the route checks); nobody changes their own role; the last
    Admin cannot be demoted."""
    check_role(new_role)
    members = MemberRepository(session, principal.workspace_id)
    target = await members.get(target_user_id)
    if target is None:
        raise NotFound("Member not found.")
    if target.user_id == principal.user_id:
        raise Conflict("You cannot change your own role.")
    if target.role == "Admin" and new_role != "Admin":
        if await members.count_with_role("Admin") <= 1:
            raise Conflict("A workspace needs at least one Admin.")
    old_role, target.role = target.role, new_role
    await session.flush()
    await AuditRepository(session, principal.workspace_id).record(
        "member.role_changed",
        principal.user_id,
        {"target": target.user.email, "from": old_role, "to": new_role},
    )
    return target


async def remove_member(
    session: AsyncSession, principal: Principal, target_user_id: uuid.UUID
) -> None:
    members = MemberRepository(session, principal.workspace_id)
    target = await members.get(target_user_id)
    if target is None:
        raise NotFound("Member not found.")
    if target.user_id == principal.user_id:
        raise Conflict("You cannot remove yourself.")
    if target.role == "Admin" and await members.count_with_role("Admin") <= 1:
        raise Conflict("A workspace needs at least one Admin.")
    email = target.user.email
    await members.remove(target)
    await AuditRepository(session, principal.workspace_id).record(
        "member.removed", principal.user_id, {"target": email}
    )


async def add_member(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    email: str,
    role: str,
    actor_id: uuid.UUID | None,
) -> WorkspaceMember:
    """Add an existing user, or change their role (used by the command-line tool)."""
    check_role(role)
    user = await UserRepository(session).get_by_email(email)
    if user is None:
        raise NotFound("No user with that email. They must register first.")
    members = MemberRepository(session, workspace_id)
    member = await members.get(user.id)
    if member is None:
        member = await members.add(user.id, role)
    else:
        if (
            member.role == "Admin"
            and role != "Admin"
            and await members.count_with_role("Admin") <= 1
        ):
            raise Conflict("A workspace needs at least one Admin.")
        member.role = role
        await session.flush()
    await AuditRepository(session, workspace_id).record(
        "member.added", actor_id, {"target": user.email, "role": role}
    )
    return member


# ---------------------------------------------------------------- invitations
async def invite(session: AsyncSession, principal: Principal, email: str, role: str) -> Invitation:
    check_role(role)
    email = email.strip().lower()
    if await MemberRepository(session, principal.workspace_id).get_by_email(email):
        raise Conflict("That person is already a member of this workspace.")
    expires = _now() + dt.timedelta(days=INVITE_LINK_DAYS)
    invitation = await InvitationRepository(session, principal.workspace_id).add(
        email, role, principal.user_id, expires
    )
    token = security.encode_token(
        get_settings().secret_key.get_secret_value(),
        "invite",
        dt.timedelta(days=INVITE_LINK_DAYS),
        {"inv": str(invitation.id), "wid": str(principal.workspace_id)},
    )
    deliver_link("Workspace invitation", email, "accept-invitation", token)
    await AuditRepository(session, principal.workspace_id).record(
        "member.invited", principal.user_id, {"target": email, "role": role}
    )
    return invitation


async def pending_invitations(session: AsyncSession, workspace_id: uuid.UUID) -> list[Invitation]:
    return await InvitationRepository(session, workspace_id).pending(_now())


async def revoke_invitation(
    session: AsyncSession, principal: Principal, invitation_id: uuid.UUID
) -> None:
    repo = InvitationRepository(session, principal.workspace_id)
    invitation = await repo.get(invitation_id)
    if invitation is None or invitation.accepted_at is not None:
        raise NotFound("Invitation not found.")
    invitation.revoked_at = _now()
    await session.flush()
    await AuditRepository(session, principal.workspace_id).record(
        "member.invitation_revoked", principal.user_id, {"target": invitation.email}
    )


async def accept_invitation(
    session: AsyncSession, principal: Principal, token: str
) -> WorkspaceMember:
    """Join the workspace named in the link. Only the invited address may accept, so a
    forwarded link is useless to anyone else; and a link works once."""
    claims = security.decode_token(get_settings().secret_key.get_secret_value(), token, "invite")
    if claims is None:
        raise InvalidToken("This invitation is invalid or has expired.")
    workspace_id = uuid.UUID(claims["wid"])
    invitation = await InvitationRepository(session, workspace_id).get(uuid.UUID(claims["inv"]))
    now = _now()
    if (
        invitation is None
        or invitation.accepted_at is not None
        or invitation.revoked_at is not None
        or invitation.expires_at <= now
    ):
        raise InvalidToken("This invitation is invalid or has expired.")
    if invitation.email != principal.email.lower():
        raise Forbidden("This invitation was sent to a different email address.")
    members = MemberRepository(session, workspace_id)
    if await members.get(principal.user_id) is not None:
        raise Conflict("You are already a member of this workspace.")
    member = await members.add(principal.user_id, invitation.role)
    invitation.accepted_at = now
    await session.flush()
    await AuditRepository(session, workspace_id).record(
        "member.joined", principal.user_id, {"role": invitation.role}
    )
    return member
