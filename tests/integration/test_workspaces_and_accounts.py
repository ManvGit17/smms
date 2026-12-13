"""Members, roles, invitations and connected accounts (services, real DB)."""

import dataclasses
import datetime as dt
import uuid

import pytest
from sqlalchemy import select

from backend.app.core import security
from backend.app.core.errors import Conflict, Forbidden, InvalidToken, NotFound, ValidationFailed
from backend.app.models import AuditLog, Invitation
from backend.app.repositories.users import UserRepository
from backend.app.services import account_service, workspace_service
from tests.conftest import principal_of

SECRET = "test-secret-key-for-the-test-suite-only-0123456789"


async def role_of(db_session, person, workspace_id):
    member = await UserRepository(db_session).membership(person.user_id, workspace_id)
    return member.role if member else None


class TestRoles:
    async def _pair(self, db_session, make_user):
        admin, other = await make_user(), await make_user()
        await workspace_service.add_member(
            db_session, admin.workspace_id, other.email, "Creator", None
        )
        return admin, other

    async def test_admin_changes_a_members_role(self, db_session, make_user):
        admin, other = await self._pair(db_session, make_user)
        member = await workspace_service.change_role(
            db_session, principal_of(admin), other.user_id, "Analyst"
        )
        assert member.role == "Analyst"

    async def test_nobody_changes_their_own_role(self, db_session, make_user):
        admin, _ = await self._pair(db_session, make_user)
        with pytest.raises(Conflict):
            await workspace_service.change_role(
                db_session, principal_of(admin), admin.user_id, "Client"
            )

    async def test_the_last_admin_cannot_be_demoted_or_removed(self, db_session, make_user):
        admin, other = await self._pair(db_session, make_user)
        ws = admin.workspace_id
        # Make `other` a second Admin, acting in the first admin's workspace.
        await workspace_service.change_role(db_session, principal_of(admin), other.user_id, "Admin")
        other_in_ws = dataclasses.replace(principal_of(other), workspace_id=ws)

        # With two Admins, one may demote the other...
        await workspace_service.change_role(db_session, other_in_ws, admin.user_id, "Creator")
        # ...and now `other` is the only one left, so every route to demote or remove
        # them is closed (the command-line tool included).
        with pytest.raises(Conflict):
            await workspace_service.add_member(db_session, ws, other.email, "Client", None)
        assert await role_of(db_session, other, ws) == "Admin"

    async def test_an_admin_can_still_be_demoted_by_the_command_when_another_exists(
        self, db_session, make_user
    ):
        admin, other = await self._pair(db_session, make_user)
        await workspace_service.change_role(db_session, principal_of(admin), other.user_id, "Admin")
        await workspace_service.add_member(
            db_session, admin.workspace_id, admin.email, "Creator", None
        )
        assert await role_of(db_session, admin, admin.workspace_id) == "Creator"

    async def test_unknown_role_and_unknown_member(self, db_session, make_user):
        admin, other = await self._pair(db_session, make_user)
        with pytest.raises(ValidationFailed):
            await workspace_service.change_role(
                db_session, principal_of(admin), other.user_id, "Owner"
            )
        with pytest.raises(NotFound):
            await workspace_service.change_role(
                db_session, principal_of(admin), uuid.uuid4(), "Client"
            )

    async def test_remove_member(self, db_session, make_user):
        admin, other = await self._pair(db_session, make_user)
        await workspace_service.remove_member(db_session, principal_of(admin), other.user_id)
        assert await role_of(db_session, other, admin.workspace_id) is None
        with pytest.raises(Conflict):
            await workspace_service.remove_member(db_session, principal_of(admin), admin.user_id)

    async def test_changes_are_audited(self, db_session, make_user):
        admin, other = await self._pair(db_session, make_user)
        await workspace_service.change_role(
            db_session, principal_of(admin), other.user_id, "Client"
        )
        entry = (
            await db_session.scalars(
                select(AuditLog).where(AuditLog.action == "member.role_changed")
            )
        ).one()
        assert entry.details == {"target": other.email, "from": "Creator", "to": "Client"}

    @pytest.mark.parametrize("role", ["Admin", "Creator", "Analyst", "Client"])
    async def test_add_member_accepts_every_role(self, db_session, make_user, role):
        owner, other = await make_user(), await make_user()
        await workspace_service.add_member(db_session, owner.workspace_id, other.email, role, None)
        assert await role_of(db_session, other, owner.workspace_id) == role

    async def test_add_member_needs_an_existing_user(self, db_session, make_user):
        owner = await make_user()
        with pytest.raises(NotFound):
            await workspace_service.add_member(
                db_session, owner.workspace_id, "ghost@example.com", "Creator", None
            )

    async def test_members_are_paged_with_a_stable_order(self, db_session, make_user):
        owner = await make_user()
        for _ in range(5):
            other = await make_user()
            await workspace_service.add_member(
                db_session, owner.workspace_id, other.email, "Client", None
            )
        seen: list[uuid.UUID] = []
        cursor = None
        for _ in range(10):
            page = await workspace_service.members_page(db_session, owner.workspace_id, cursor, 2)
            seen += [m.user_id for m in page.items]
            cursor = page.next_cursor
            if cursor is None:
                break
        assert len(seen) == 6 and len(set(seen)) == 6  # nobody skipped or repeated

    async def test_summary_counts(self, db_session, make_user):
        owner = await make_user()
        summary = await workspace_service.summary(db_session, owner.workspace_id)
        assert summary == {"drafts": 0, "scheduled": 0, "published": 0, "failed": 0, "accounts": 0}


class TestInvitations:
    async def _invite(self, db_session, links, make_user, role="Creator", email=None):
        admin, guest = await make_user(), await make_user(email)
        invitation = await workspace_service.invite(
            db_session, principal_of(admin), guest.email, role
        )
        return admin, guest, invitation, links["Workspace invitation"][-1][1]

    async def test_the_invited_person_joins_with_the_invited_role(
        self, db_session, links, make_user
    ):
        admin, guest, _, token = await self._invite(db_session, links, make_user, "Analyst")
        member = await workspace_service.accept_invitation(db_session, principal_of(guest), token)
        assert member.workspace_id == admin.workspace_id and member.role == "Analyst"

    async def test_a_link_works_once(self, db_session, links, make_user):
        _, guest, _, token = await self._invite(db_session, links, make_user)
        await workspace_service.accept_invitation(db_session, principal_of(guest), token)
        with pytest.raises(InvalidToken):
            await workspace_service.accept_invitation(db_session, principal_of(guest), token)

    async def test_only_the_invited_address_may_accept(self, db_session, links, make_user):
        _, _, _, token = await self._invite(db_session, links, make_user)
        thief = await make_user()
        with pytest.raises(Forbidden):
            await workspace_service.accept_invitation(db_session, principal_of(thief), token)

    async def test_a_revoked_invitation_is_dead(self, db_session, links, make_user):
        admin, guest, invitation, token = await self._invite(db_session, links, make_user)
        await workspace_service.revoke_invitation(db_session, principal_of(admin), invitation.id)
        with pytest.raises(InvalidToken):
            await workspace_service.accept_invitation(db_session, principal_of(guest), token)
        assert await workspace_service.pending_invitations(db_session, admin.workspace_id) == []

    async def test_an_expired_invitation_is_dead(self, db_session, links, make_user):
        _, guest, invitation, token = await self._invite(db_session, links, make_user)
        invitation.expires_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=1)
        await db_session.flush()
        with pytest.raises(InvalidToken):
            await workspace_service.accept_invitation(db_session, principal_of(guest), token)

    async def test_inviting_an_existing_member_is_refused(self, db_session, make_user):
        admin, other = await make_user(), await make_user()
        await workspace_service.add_member(
            db_session, admin.workspace_id, other.email, "Client", None
        )
        with pytest.raises(Conflict):
            await workspace_service.invite(db_session, principal_of(admin), other.email, "Creator")

    async def test_a_token_with_another_invitation_id_is_refused(
        self, db_session, links, make_user
    ):
        admin, guest, _, _ = await self._invite(db_session, links, make_user)
        forged = security.encode_token(
            SECRET, "invite", dt.timedelta(days=1),
            {"inv": str(uuid.uuid4()), "wid": str(admin.workspace_id)},
        )  # fmt: skip
        with pytest.raises(InvalidToken):
            await workspace_service.accept_invitation(db_session, principal_of(guest), forged)

    async def test_a_token_cannot_be_pointed_at_a_different_workspace(
        self, db_session, links, make_user
    ):
        """The workspace id in the token is signed, and the invitation must belong to it."""
        _, guest, invitation, _ = await self._invite(db_session, links, make_user)
        other_admin = await make_user()
        forged = security.encode_token(
            SECRET, "invite", dt.timedelta(days=1),
            {"inv": str(invitation.id), "wid": str(other_admin.workspace_id)},
        )  # fmt: skip
        with pytest.raises(InvalidToken):
            await workspace_service.accept_invitation(db_session, principal_of(guest), forged)

    async def test_invitations_are_stored_without_the_token(self, db_session, links, make_user):
        _, _, _, token = await self._invite(db_session, links, make_user)
        row = (await db_session.scalars(select(Invitation))).one()
        assert token not in repr(row.__dict__)


class TestAccounts:
    async def test_connect_and_list(self, db_session, make_user):
        person = await make_user()
        account = await account_service.connect_account(
            db_session, person.workspace_id, person.user_id, "Twitter", "acct_9", " Nine "
        )
        assert (account.platform, account.account_id, account.display_name) == (
            "Twitter",
            "acct_9",
            "Nine",
        )
        page = await account_service.accounts_page(db_session, person.workspace_id, None, 10)
        assert [a.id for a in page.items] == [account.id]

    async def test_a_duplicate_is_refused_and_the_session_survives(self, db_session, make_user):
        person = await make_user()
        args = (db_session, person.workspace_id, person.user_id, "Twitter", "acct_9", None)
        await account_service.connect_account(*args)
        with pytest.raises(Conflict):
            await account_service.connect_account(*args)
        page = await account_service.accounts_page(db_session, person.workspace_id, None, 10)
        assert len(page.items) == 1

    async def test_the_same_account_id_on_two_platforms_is_allowed(self, db_session, make_user):
        person = await make_user()
        for platform in ("Twitter", "Facebook"):
            await account_service.connect_account(
                db_session, person.workspace_id, person.user_id, platform, "same_id", None
            )

    @pytest.mark.parametrize(
        "platform, account_id",
        [("MySpace", "valid_id"), ("Twitter", "will_fail"), ("Twitter", "ab"), ("Twitter", "  ")],
    )
    async def test_invalid_connections_are_refused(
        self, db_session, make_user, platform, account_id
    ):
        person = await make_user()
        with pytest.raises(ValidationFailed):
            await account_service.connect_account(
                db_session, person.workspace_id, person.user_id, platform, account_id, None
            )

    async def test_disconnect_by_id(self, db_session, make_user):
        person = await make_user()
        keep = await account_service.connect_account(
            db_session, person.workspace_id, person.user_id, "Twitter", "same_id", None
        )
        gone = await account_service.connect_account(
            db_session, person.workspace_id, person.user_id, "Facebook", "same_id", None
        )
        await account_service.disconnect_account(
            db_session, person.workspace_id, person.user_id, gone.id
        )
        page = await account_service.accounts_page(db_session, person.workspace_id, None, 10)
        assert [a.id for a in page.items] == [keep.id]
        with pytest.raises(NotFound):
            await account_service.disconnect_account(
                db_session, person.workspace_id, person.user_id, gone.id
            )

    async def test_bulk_connect_reports_each_outcome(self, db_session, make_user):
        person = await make_user()
        await account_service.connect_account(
            db_session, person.workspace_id, person.user_id, "Twitter", "dup", None
        )
        connected, skipped = await account_service.connect_many(
            db_session,
            person.workspace_id,
            person.user_id,
            "Twitter",
            ["new1", "dup", "bad_fail", "new1"],
        )
        assert [a.account_id for a in connected] == ["new1"]
        assert {s["account_id"] for s in skipped} == {"dup", "bad_fail"}

    async def test_connect_and_disconnect_are_audited(self, db_session, make_user):
        person = await make_user()
        account = await account_service.connect_account(
            db_session, person.workspace_id, person.user_id, "Twitter", "a_1", None
        )
        await account_service.disconnect_account(
            db_session, person.workspace_id, person.user_id, account.id
        )
        actions = [a.action for a in await db_session.scalars(select(AuditLog))]
        assert "account.connected" in actions and "account.disconnected" in actions

    def test_simulated_oauth(self):
        assert account_service.simulate_oauth_flow("Twitter", "good_id")[0]
        assert not account_service.simulate_oauth_flow("Twitter", "will_fail")[0]
