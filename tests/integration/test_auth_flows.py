"""Sign-up, verification, login, sessions, password reset and change (services, real DB)."""

import datetime as dt

import pytest
from pwdlib import PasswordHash
from pwdlib.hashers.bcrypt import BcryptHasher
from sqlalchemy import func, select

from backend.app.core import security
from backend.app.core.errors import (
    EmailNotVerified,
    InvalidToken,
    Unauthorized,
    ValidationFailed,
)
from backend.app.models import AuditLog, RefreshToken, User, WorkspaceMember
from backend.app.repositories.users import UserRepository
from backend.app.services import auth_service, session_service
from tests.conftest import GOOD_PASSWORD

SECRET = "test-secret-key-for-the-test-suite-only-0123456789"
NEW_PASSWORD = "a brand new long passphrase"


async def user_count(db_session) -> int:
    return await db_session.scalar(select(func.count()).select_from(User))


class TestRegistration:
    async def test_creates_an_unverified_user_and_a_personal_workspace_with_them_as_admin(
        self, db_session, links
    ):
        await auth_service.register(db_session, "New@Example.com", GOOD_PASSWORD, "Nina")
        user = await UserRepository(db_session).get_by_email("new@example.com")
        assert user.email == "new@example.com" and user.email_verified_at is None
        [member] = await UserRepository(db_session).memberships(user.id)
        assert member.role == "Admin" and member.workspace.name == "Nina's workspace"
        assert links["Email verification"] == [
            ("new@example.com", links["Email verification"][0][1])
        ]

    async def test_the_password_is_stored_as_an_argon2id_hash(self, db_session):
        await auth_service.register(db_session, "h@example.com", GOOD_PASSWORD, "H")
        user = await UserRepository(db_session).get_by_email("h@example.com")
        assert bytes(user.password_hash).startswith(b"$argon2id$")
        assert GOOD_PASSWORD.encode() not in bytes(user.password_hash)

    async def test_registering_an_existing_email_looks_identical_and_changes_nothing(
        self, db_session, links, make_user
    ):
        person = await make_user("taken@example.com")
        before = await user_count(db_session)
        await auth_service.register(db_session, "TAKEN@example.com", GOOD_PASSWORD, "Impostor")
        assert await user_count(db_session) == before  # no new user, and no exception
        assert "Email verification" not in links  # nobody is emailed
        user = await UserRepository(db_session).get(person.user_id)
        assert user.name != "Impostor"

    async def test_a_weak_password_is_refused_before_anything_is_created(self, db_session, links):
        with pytest.raises(ValidationFailed):
            await auth_service.register(db_session, "w@example.com", "short", "W")
        assert await user_count(db_session) == 0 and not links

    async def test_registration_is_audited(self, db_session):
        await auth_service.register(db_session, "a@example.com", GOOD_PASSWORD, "A")
        assert "user.registered" in [a.action for a in await db_session.scalars(select(AuditLog))]


class TestEmailVerification:
    async def test_the_emailed_token_verifies_the_address(self, db_session, links):
        await auth_service.register(db_session, "v@example.com", GOOD_PASSWORD, "V")
        _email, token = links["Email verification"][0]
        await auth_service.verify_email(db_session, token)
        user = await UserRepository(db_session).get_by_email("v@example.com")
        assert user.email_verified_at is not None

    async def test_opening_the_link_twice_is_harmless(self, db_session, links):
        await auth_service.register(db_session, "v@example.com", GOOD_PASSWORD, "V")
        token = links["Email verification"][0][1]
        await auth_service.verify_email(db_session, token)
        first = (await UserRepository(db_session).get_by_email("v@example.com")).email_verified_at
        await auth_service.verify_email(db_session, token)
        assert (
            await UserRepository(db_session).get_by_email("v@example.com")
        ).email_verified_at == first

    @pytest.mark.parametrize("token", ["garbage-token-value", ""])
    async def test_a_bad_token_is_refused(self, db_session, token):
        with pytest.raises(InvalidToken):
            await auth_service.verify_email(db_session, token)

    async def test_a_token_made_for_another_purpose_is_refused(self, db_session, make_user):
        person = await make_user("x@example.com", verified=False)
        reset_token = security.encode_token(
            SECRET, "reset", dt.timedelta(minutes=5), {"em": person.email, "fp": "x"}
        )
        with pytest.raises(InvalidToken):
            await auth_service.verify_email(db_session, reset_token)

    async def test_resending_is_silent_about_unknown_and_already_verified_addresses(
        self, db_session, links, make_user
    ):
        await make_user("done@example.com")  # already verified
        await make_user("todo@example.com", verified=False)
        for email in ("nobody@example.com", "done@example.com"):
            await auth_service.resend_verification(db_session, email)
        assert not links
        await auth_service.resend_verification(db_session, "todo@example.com")
        assert len(links["Email verification"]) == 1


class TestLogin:
    async def test_success_starts_a_session_in_the_personal_workspace(self, db_session, make_user):
        person = await make_user()
        issued, user, member = await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        assert user.id == person.user_id and member.workspace_id == person.workspace_id
        assert issued.access_token and issued.refresh_token and issued.csrf_token

    async def test_wrong_password_and_unknown_email_give_the_same_error(
        self, db_session, make_user
    ):
        person = await make_user()
        with pytest.raises(Unauthorized) as wrong:
            await auth_service.login(db_session, person.email, "not the password at all")
        with pytest.raises(Unauthorized) as unknown:
            await auth_service.login(db_session, "nobody@example.com", GOOD_PASSWORD)
        assert wrong.value.detail == unknown.value.detail == auth_service.LOGIN_FAILED

    async def test_an_unknown_email_still_costs_one_password_check(self, db_session, monkeypatch):
        """Equal work on both paths, so response time does not reveal registered emails."""
        calls = []
        original = auth_service._verify

        async def counting(password, stored):
            calls.append(stored)
            return await original(password, stored)

        monkeypatch.setattr(auth_service, "_verify", counting)
        with pytest.raises(Unauthorized):
            await auth_service.login(db_session, "nobody@example.com", GOOD_PASSWORD)
        assert calls == [security.DUMMY_HASH]

    async def test_correct_password_on_an_unverified_account_says_so(self, db_session, make_user):
        person = await make_user(verified=False)
        with pytest.raises(EmailNotVerified):
            await auth_service.login(db_session, person.email, GOOD_PASSWORD)

    async def test_wrong_password_on_an_unverified_account_does_not_say_so(
        self, db_session, make_user
    ):
        """Only the owner knows the password, so only they learn the account exists."""
        person = await make_user(verified=False)
        with pytest.raises(Unauthorized) as e:
            await auth_service.login(db_session, person.email, "wrong wrong wrong wrong")
        assert not isinstance(e.value, EmailNotVerified)

    async def test_login_is_case_insensitive_on_the_email(self, db_session, make_user):
        person = await make_user("Mixed@Example.com")
        await auth_service.login(db_session, "MIXED@example.COM", GOOD_PASSWORD)
        assert person.email == "mixed@example.com"

    async def test_an_old_bcrypt_hash_still_works_and_is_replaced_by_argon2id(
        self, db_session, make_user
    ):
        person = await make_user()
        user = await UserRepository(db_session).get(person.user_id)
        user.password_hash = PasswordHash((BcryptHasher(),)).hash(GOOD_PASSWORD).encode()
        await db_session.flush()
        assert bytes(user.password_hash).startswith(b"$2")

        await auth_service.login(db_session, person.email, GOOD_PASSWORD)  # works with bcrypt
        assert bytes(user.password_hash).startswith(b"$argon2id$")  # and upgraded itself
        await auth_service.login(db_session, person.email, GOOD_PASSWORD)  # still works

    async def test_a_failed_login_does_not_upgrade_the_hash(self, db_session, make_user):
        person = await make_user()
        user = await UserRepository(db_session).get(person.user_id)
        old = PasswordHash((BcryptHasher(),)).hash(GOOD_PASSWORD).encode()
        user.password_hash = old
        await db_session.flush()
        with pytest.raises(Unauthorized):
            await auth_service.login(db_session, person.email, "wrong wrong wrong wrong")
        assert bytes(user.password_hash) == old

    async def test_the_refresh_token_is_stored_only_as_a_hash(self, db_session, make_user):
        person = await make_user()
        issued, _, _ = await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        row = (await db_session.scalars(select(RefreshToken))).one()
        assert row.token_hash == security.hash_opaque_token(issued.refresh_token)
        assert issued.refresh_token not in (row.token_hash, str(row.family_id))


class TestSessions:
    async def _login(self, db_session, make_user):
        person = await make_user()
        issued, _, _ = await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        return person, issued

    async def test_rotation_issues_a_new_pair_and_retires_the_old_token(
        self, db_session, make_user
    ):
        _, first = await self._login(db_session, make_user)
        second = await session_service.rotate(db_session, first.refresh_token)
        assert second.refresh_token != first.refresh_token
        assert second.access_token != first.access_token
        rows = (await db_session.scalars(select(RefreshToken))).all()
        assert len(rows) == 2 and len({r.family_id for r in rows}) == 1
        assert sum(r.used_at is not None for r in rows) == 1

    async def test_the_new_token_keeps_working_down_the_chain(self, db_session, make_user):
        _, session = await self._login(db_session, make_user)
        for _ in range(3):
            session = await session_service.rotate(db_session, session.refresh_token)

    async def _age_the_use(self, db_session, seconds):
        """Pretend the retired token was used `seconds` ago."""
        for row in (await db_session.scalars(select(RefreshToken))).all():
            if row.used_at is not None:
                row.used_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=seconds)
        await db_session.flush()

    async def test_reusing_a_retired_token_long_afterwards_revokes_the_whole_login(
        self, db_session, make_user
    ):
        """Someone copied a refresh token: when the old one comes back, everyone is out."""
        _, first = await self._login(db_session, make_user)
        second = await session_service.rotate(db_session, first.refresh_token)
        await self._age_the_use(db_session, session_service.REUSE_GRACE_SECONDS + 5)
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, first.refresh_token)  # the copy
        with pytest.raises(Unauthorized):  # the legitimate newest token is dead too
            await session_service.rotate(db_session, second.refresh_token)
        rows = (await db_session.scalars(select(RefreshToken))).all()
        assert all(r.revoked_at is not None for r in rows)

    async def test_a_simultaneous_second_refresh_is_refused_but_does_not_log_the_user_out(
        self, db_session, make_user
    ):
        """Two tabs refreshing at the same instant must not look like theft."""
        _, first = await self._login(db_session, make_user)
        second = await session_service.rotate(db_session, first.refresh_token)
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, first.refresh_token)  # the loser of the race
        third = await session_service.rotate(db_session, second.refresh_token)  # still logged in
        assert third.refresh_token != second.refresh_token

    async def test_reuse_in_one_login_does_not_log_out_another_login(self, db_session, make_user):
        person = await make_user()
        a, _, _ = await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        b, _, _ = await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        await session_service.rotate(db_session, a.refresh_token)
        await self._age_the_use(db_session, session_service.REUSE_GRACE_SECONDS + 5)
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, a.refresh_token)
        await session_service.rotate(db_session, b.refresh_token)  # unaffected

    @pytest.mark.parametrize("token", [None, "", "never-issued-token-value"])
    async def test_missing_or_unknown_tokens_are_refused(self, db_session, token):
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, token)

    async def test_an_expired_refresh_token_is_refused(self, db_session, make_user):
        _, issued = await self._login(db_session, make_user)
        row = (await db_session.scalars(select(RefreshToken))).one()
        row.expires_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=1)
        await db_session.flush()
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, issued.refresh_token)

    async def test_logout_revokes_the_login(self, db_session, make_user):
        _, issued = await self._login(db_session, make_user)
        await session_service.end_session(db_session, issued.refresh_token)
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, issued.refresh_token)

    async def test_logout_with_an_unknown_token_is_not_an_error(self, db_session):
        await session_service.end_session(db_session, "never-issued")
        await session_service.end_session(db_session, None)

    async def test_rotation_can_move_to_another_workspace_only_if_still_a_member(
        self, db_session, make_user
    ):
        person, issued = await self._login(db_session, make_user)
        other = await make_user()
        db_session.add(
            WorkspaceMember(workspace_id=other.workspace_id, user_id=person.user_id, role="Client")
        )
        await db_session.flush()
        moved = await session_service.rotate(db_session, issued.refresh_token, other.workspace_id)
        assert moved.workspace_id == other.workspace_id
        stranger = await make_user()
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, moved.refresh_token, stranger.workspace_id)

    async def test_a_removed_member_cannot_refresh(self, db_session, make_user):
        person, issued = await self._login(db_session, make_user)
        member = await UserRepository(db_session).membership(person.user_id, person.workspace_id)
        await db_session.delete(member)
        await db_session.flush()
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, issued.refresh_token)


class TestPasswordReset:
    async def _token(self, links):
        return links["Password reset"][-1][1]

    async def test_a_valid_link_sets_the_new_password_and_ends_every_session(
        self, db_session, links, make_user
    ):
        person = await make_user()
        issued, _, _ = await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        await auth_service.request_password_reset(db_session, person.email)
        await auth_service.reset_password(db_session, await self._token(links), NEW_PASSWORD)
        await auth_service.login(db_session, person.email, NEW_PASSWORD)
        with pytest.raises(Unauthorized):
            await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        with pytest.raises(Unauthorized):  # sessions from before the reset are dead
            await session_service.rotate(db_session, issued.refresh_token)

    async def test_the_link_works_once(self, db_session, links, make_user):
        person = await make_user()
        await auth_service.request_password_reset(db_session, person.email)
        token = await self._token(links)
        await auth_service.reset_password(db_session, token, NEW_PASSWORD)
        with pytest.raises(InvalidToken):
            await auth_service.reset_password(db_session, token, "another new long passphrase")

    async def test_requesting_for_an_unknown_email_sends_nothing_and_raises_nothing(
        self, db_session, links
    ):
        await auth_service.request_password_reset(db_session, "nobody@example.com")
        assert "Password reset" not in links

    async def test_requesting_a_reset_never_changes_the_password(
        self, db_session, links, make_user
    ):
        person = await make_user()
        before = (await UserRepository(db_session).get(person.user_id)).password_hash
        await auth_service.request_password_reset(db_session, person.email)
        assert (await UserRepository(db_session).get(person.user_id)).password_hash == before

    async def test_a_link_for_one_user_cannot_reset_another(self, db_session, links, make_user):
        alice, bob = await make_user(), await make_user()
        await auth_service.request_password_reset(db_session, alice.email)
        await auth_service.reset_password(db_session, await self._token(links), NEW_PASSWORD)
        await auth_service.login(db_session, bob.email, GOOD_PASSWORD)  # unchanged

    async def test_tampered_and_wrong_purpose_tokens_are_refused(
        self, db_session, links, make_user
    ):
        person = await make_user()
        await auth_service.request_password_reset(db_session, person.email)
        token = await self._token(links)
        tampered = token[:-3] + ("AAA" if token[-3:] != "AAA" else "BBB")
        with pytest.raises(InvalidToken):
            await auth_service.reset_password(db_session, tampered, NEW_PASSWORD)
        access = security.encode_token(
            SECRET, "access", dt.timedelta(minutes=5), {"em": person.email}
        )
        with pytest.raises(InvalidToken):
            await auth_service.reset_password(db_session, access, NEW_PASSWORD)

    async def test_the_new_password_must_meet_the_policy(self, db_session, links, make_user):
        person = await make_user()
        await auth_service.request_password_reset(db_session, person.email)
        with pytest.raises(ValidationFailed):
            await auth_service.reset_password(db_session, await self._token(links), "short")

    async def test_following_the_emailed_link_also_verifies_an_unverified_address(
        self, db_session, links, make_user
    ):
        person = await make_user(verified=False)
        await auth_service.request_password_reset(db_session, person.email)
        await auth_service.reset_password(db_session, await self._token(links), NEW_PASSWORD)
        assert (await UserRepository(db_session).get(person.user_id)).email_verified_at is not None


class TestChangePasswordAndProfile:
    async def test_needs_the_current_password(self, db_session, make_user):
        person = await make_user()
        with pytest.raises(ValidationFailed):
            await auth_service.change_password(
                db_session, person.user_id, "not the current one!", NEW_PASSWORD
            )

    async def test_change_ends_every_session(self, db_session, make_user):
        person = await make_user()
        issued, _, _ = await auth_service.login(db_session, person.email, GOOD_PASSWORD)
        await auth_service.change_password(db_session, person.user_id, GOOD_PASSWORD, NEW_PASSWORD)
        with pytest.raises(Unauthorized):
            await session_service.rotate(db_session, issued.refresh_token)
        await auth_service.login(db_session, person.email, NEW_PASSWORD)

    async def test_the_new_password_must_meet_the_policy(self, db_session, make_user):
        person = await make_user()
        with pytest.raises(ValidationFailed):
            await auth_service.change_password(db_session, person.user_id, GOOD_PASSWORD, "short")

    async def test_timezone_is_validated(self, db_session, make_user):
        person = await make_user()
        user = await auth_service.update_profile(
            db_session, person.user_id, "New Name", "Asia/Kolkata"
        )
        assert (user.name, user.timezone) == ("New Name", "Asia/Kolkata")
        with pytest.raises(ValidationFailed):
            await auth_service.update_profile(db_session, person.user_id, None, "Mars/Olympus")
        assert user.timezone == "Asia/Kolkata"

    async def test_partial_updates_leave_the_rest_alone(self, db_session, make_user):
        person = await make_user(name="Keep Me")
        user = await auth_service.update_profile(db_session, person.user_id, None, "Europe/Paris")
        assert (user.name, user.timezone) == ("Keep Me", "Europe/Paris")
