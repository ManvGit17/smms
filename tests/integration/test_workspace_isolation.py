"""A member of workspace A can never read or change workspace B's data.

Checked at two levels here: the repositories (where the scoping lives) and the services.
The HTTP level is in tests/api/test_isolation_api.py. Another workspace's id behaves
exactly like an id that does not exist.
"""

import uuid

import pytest
from sqlalchemy import select

from backend.app.core.errors import Forbidden, NotFound, ValidationFailed
from backend.app.models import MediaAsset, Post
from backend.app.repositories.scoped import (
    InvitationRepository,
    MediaRepository,
    MemberRepository,
    PostRepository,
    SocialAccountRepository,
)
from backend.app.services import account_service, post_service, workspace_service
from backend.app.services.post_service import UploadedFile
from tests.conftest import principal_of

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64


@pytest.fixture
async def two(db_session, make_user, force_state):
    """Alice (workspace A, empty) and Bob (workspace B, with an account, a draft with a
    file, a failed post and a pending invitation)."""
    alice, bob = (
        await make_user("alice@example.com", "Alice"),
        await make_user("bob@example.com", "Bob"),
    )
    account = await account_service.connect_account(
        db_session, bob.workspace_id, bob.user_id, "Facebook", "bob_acct", None
    )
    draft = await post_service.create_draft(
        db_session, bob.workspace_id, bob.user_id, "Secret", "bob's draft", [account.id]
    )
    await post_service.add_media(
        db_session, bob.workspace_id, bob.user_id, draft.id, [UploadedFile("b.jpg", JPEG)]
    )
    failing = await post_service.create_draft(
        db_session, bob.workspace_id, bob.user_id, "", "bob failed", [account.id]
    )
    await post_service.publish_post(db_session, bob.workspace_id, bob.user_id, failing.id)
    await force_state(failing.id, "failed", "x")
    invitation = await workspace_service.invite(
        db_session, principal_of(bob), "guest@example.com", "Client"
    )
    asset = (await db_session.scalars(select(MediaAsset))).one()
    return alice, bob, account, draft, failing, asset, invitation


class TestRepositories:
    async def test_accounts(self, db_session, two):
        alice, bob, account, *_ = two
        repo = SocialAccountRepository(db_session, alice.workspace_id)
        assert (await repo.page(None, 10)).items == []
        assert await repo.get(account.id) is None
        assert await repo.get_many([account.id]) == []
        assert await repo.count() == 0
        assert (
            await SocialAccountRepository(db_session, bob.workspace_id).get(account.id) is not None
        )

    async def test_posts(self, db_session, two):
        alice, bob, _, draft, failing, *_ = two
        repo = PostRepository(db_session, alice.workspace_id)
        every_status = ["draft", "scheduled", "published", "failed"]
        assert (await repo.page(every_status, "created_desc", None, 10)).items == []
        assert await repo.get(draft.id) is None and await repo.get(failing.id) is None
        assert await repo.count(every_status) == 0
        assert await PostRepository(db_session, bob.workspace_id).get(draft.id) is not None

    async def test_media(self, db_session, two):
        alice, bob, *_, asset, _ = two
        assert await MediaRepository(db_session, alice.workspace_id).get(asset.id) is None
        assert await MediaRepository(db_session, bob.workspace_id).get(asset.id) is not None

    async def test_members_and_invitations(self, db_session, two):
        alice, bob, *_, invitation = two
        assert await MemberRepository(db_session, alice.workspace_id).get(bob.user_id) is None
        assert (
            await MemberRepository(db_session, alice.workspace_id).get_by_email(bob.email) is None
        )
        assert await InvitationRepository(db_session, alice.workspace_id).get(invitation.id) is None
        assert await MemberRepository(db_session, bob.workspace_id).get(bob.user_id) is not None


class TestServices:
    async def test_cannot_read_edit_schedule_publish_or_delete_another_workspaces_post(
        self, db_session, two
    ):
        alice, _, _, draft, failing, *_ = two
        args = (db_session, alice.workspace_id, alice.user_id)
        with pytest.raises(NotFound):
            await post_service.get_post(db_session, alice.workspace_id, draft.id)
        for call in (
            post_service.update_post(*args, draft.id, "hacked", None, None),
            post_service.schedule_post(*args, draft.id, post_service.utcnow().replace(year=2099)),
            post_service.publish_post(*args, draft.id),
            post_service.retry_post(*args, failing.id),
            post_service.delete_post(*args, draft.id),
            post_service.add_media(*args, draft.id, [UploadedFile("x.jpg", JPEG)]),
        ):
            with pytest.raises(NotFound):
                await call
        untouched = await db_session.scalars(select(Post).where(Post.id == draft.id))
        assert untouched.one().title == "Secret"

    async def test_cannot_post_to_another_workspaces_account(self, db_session, two):
        alice, _, account, *_ = two
        with pytest.raises(ValidationFailed, match="Unknown account"):
            await post_service.create_draft(
                db_session, alice.workspace_id, alice.user_id, "T", "c", [account.id]
            )

    async def test_cannot_move_a_post_onto_another_workspaces_account(
        self, db_session, two, make_user
    ):
        alice, _, bob_account, *_ = two
        mine = await post_service.create_draft(
            db_session, alice.workspace_id, alice.user_id, "T", "c", []
        )
        with pytest.raises(ValidationFailed, match="Unknown account"):
            await post_service.update_post(
                db_session, alice.workspace_id, alice.user_id, mine.id, None, None, [bob_account.id]
            )

    async def test_cannot_disconnect_another_workspaces_account(self, db_session, two):
        alice, bob, account, *_ = two
        with pytest.raises(NotFound):
            await account_service.disconnect_account(
                db_session, alice.workspace_id, alice.user_id, account.id
            )
        page = await account_service.accounts_page(db_session, bob.workspace_id, None, 10)
        assert len(page.items) == 1

    async def test_cannot_read_another_workspaces_media(self, db_session, two):
        alice, bob, *_, asset, _ = two
        with pytest.raises(NotFound):
            await post_service.read_media(db_session, alice.workspace_id, asset.id)
        await post_service.read_media(db_session, bob.workspace_id, asset.id)

    async def test_cannot_remove_another_workspaces_media_through_your_own_post(
        self, db_session, two
    ):
        alice, _, _, _, _, asset, _ = two
        mine = await post_service.create_draft(
            db_session, alice.workspace_id, alice.user_id, "T", "c", []
        )
        with pytest.raises(NotFound):
            await post_service.remove_media(
                db_session, alice.workspace_id, alice.user_id, mine.id, asset.id
            )

    async def test_cannot_change_roles_or_remove_members_in_another_workspace(
        self, db_session, two
    ):
        alice, bob, *_ = two
        # Alice acting with Bob's workspace id forged into her identity is not a thing the
        # API can produce, but the repository still refuses to find Bob's member for her
        # own workspace id, which is what a real request carries.
        with pytest.raises(NotFound):
            await workspace_service.change_role(
                db_session, principal_of(alice), bob.user_id, "Client"
            )
        with pytest.raises(NotFound):
            await workspace_service.remove_member(db_session, principal_of(alice), bob.user_id)

    async def test_cannot_revoke_or_accept_another_workspaces_invitation(
        self, db_session, two, make_user, links
    ):
        alice, bob, *_, invitation = two
        with pytest.raises(NotFound):
            await workspace_service.revoke_invitation(
                db_session, principal_of(alice), invitation.id
            )
        assert await workspace_service.pending_invitations(db_session, alice.workspace_id) == []
        token = links["Workspace invitation"][-1][1]
        with pytest.raises(Forbidden):  # the link is for guest@example.com, not for Alice
            await workspace_service.accept_invitation(db_session, principal_of(alice), token)

    async def test_summary_counts_only_this_workspace(self, db_session, two):
        alice, bob, *_ = two
        assert (await workspace_service.summary(db_session, alice.workspace_id))["accounts"] == 0
        summary = await workspace_service.summary(db_session, bob.workspace_id)
        assert summary["accounts"] == 1 and summary["drafts"] == 1 and summary["failed"] == 1

    async def test_a_random_workspace_id_sees_nothing(self, db_session, two):
        nobody = uuid.uuid4()
        assert (
            await post_service.list_posts(
                db_session, nobody, ["draft", "failed"], "created_desc", None, 10
            )
        ).items == []
        assert (await account_service.accounts_page(db_session, nobody, None, 10)).items == []
