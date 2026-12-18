"""Workspaces, members, invitations, switching, isolation over HTTP, and analytics."""

import pytest

from backend.app.services import workspace_service
from tests.api.test_auth_api import is_problem
from tests.conftest import API, logged_out

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64


@pytest.fixture
async def team(client, db_session, make_user, login_as):
    """An Admin (logged in) with a Creator and an Analyst in the same workspace."""
    admin = await login_as(await make_user("admin@example.com", "Admin"))
    creator, analyst = (
        await make_user("creator@example.com", "Creator"),
        await make_user("analyst@example.com", "Analyst"),
    )
    await workspace_service.add_member(
        db_session, admin.workspace_id, creator.email, "Creator", None
    )
    await workspace_service.add_member(
        db_session, admin.workspace_id, analyst.email, "Analyst", None
    )
    return admin, creator, analyst


class TestWorkspaces:
    async def test_my_workspaces_and_the_current_one(self, client, team):
        admin, *_ = team
        mine = (await client.get(f"{API}/workspaces")).json()
        assert mine["next_cursor"] is None and [w["id"] for w in mine["items"]] == [
            str(admin.workspace_id)
        ]
        current = (await client.get(f"{API}/workspaces/current")).json()
        assert (current["id"], current["role"]) == (str(admin.workspace_id), "Admin")

    async def test_summary_counts(self, client, team):
        await client.post(f"{API}/posts", json={"content": "a draft"})
        await client.post(f"{API}/accounts", json={"platform": "Twitter", "account_id": "acct_x"})
        assert (await client.get(f"{API}/workspaces/current/summary")).json() == {
            "drafts": 1, "scheduled": 0, "published": 0, "failed": 0, "accounts": 1,
        }  # fmt: skip

    async def test_members_are_listed_and_paged(self, client, team):
        page = (await client.get(f"{API}/workspaces/current/members?limit=2")).json()
        assert len(page["items"]) == 2 and page["next_cursor"]
        rest = (
            await client.get(
                f"{API}/workspaces/current/members?limit=2&cursor={page['next_cursor']}"
            )
        ).json()
        emails = {m["email"] for m in page["items"] + rest["items"]}
        assert emails == {"admin@example.com", "creator@example.com", "analyst@example.com"}
        assert set(page["items"][0]) == {"user_id", "email", "name", "role", "joined_at"}

    async def test_change_a_role_and_the_rules_around_it(self, client, team):
        admin, creator, _ = team
        changed = await client.patch(
            f"{API}/workspaces/current/members/{creator.user_id}", json={"role": "Client"}
        )
        assert changed.status_code == 200 and changed.json()["role"] == "Client"
        is_problem(
            await client.patch(
                f"{API}/workspaces/current/members/{admin.user_id}", json={"role": "Client"}
            ),
            409,
        )
        is_problem(
            await client.patch(
                f"{API}/workspaces/current/members/{creator.user_id}", json={"role": "Owner"}
            ),
            422,
        )

    async def test_remove_a_member(self, client, team):
        _, creator, _ = team
        assert (
            await client.delete(f"{API}/workspaces/current/members/{creator.user_id}")
        ).status_code == 204
        is_problem(await client.delete(f"{API}/workspaces/current/members/{creator.user_id}"), 404)

    async def test_users_me_and_profile_update(self, client, team):
        me = (await client.get(f"{API}/users/me")).json()
        assert (
            me["email"] == "admin@example.com"
            and me["timezone"] == "UTC"
            and me["email_verified"] is True
        )
        updated = (
            await client.patch(
                f"{API}/users/me", json={"name": "Renamed", "timezone": "Asia/Kolkata"}
            )
        ).json()
        assert (updated["name"], updated["timezone"]) == ("Renamed", "Asia/Kolkata")
        is_problem(await client.patch(f"{API}/users/me", json={"timezone": "Mars/Olympus"}), 422)
        is_problem(await client.patch(f"{API}/users/me", json={"name": ""}), 422)


class TestInvitationsAndSwitching:
    async def test_the_whole_invitation_journey(self, client, links, team, make_user, login_as):
        admin, *_ = team
        guest = await make_user("guest@example.com", "Guest")
        created = await client.post(
            f"{API}/workspaces/current/invitations",
            json={"email": "Guest@Example.com", "role": "Analyst"},
        )
        assert created.status_code == 201 and created.json()["email"] == "guest@example.com"
        assert "token" not in created.text  # the link is only ever emailed
        pending = (await client.get(f"{API}/workspaces/current/invitations")).json()["items"]
        assert [i["email"] for i in pending] == ["guest@example.com"]

        token = links["Workspace invitation"][-1][1]
        logged_out(client)
        await login_as(guest)
        joined = await client.post(f"{API}/invitations/accept", json={"token": token})
        assert joined.status_code == 200
        assert (joined.json()["id"], joined.json()["role"]) == (str(admin.workspace_id), "Analyst")
        is_problem(
            await client.post(f"{API}/invitations/accept", json={"token": token}),
            422,
            "invalid-token",
        )  # once

        # The guest now has two workspaces and can switch to the new one.
        mine = (await client.get(f"{API}/workspaces")).json()["items"]
        assert {w["id"] for w in mine} == {str(guest.workspace_id), str(admin.workspace_id)}
        switched = await client.put(
            f"{API}/auth/workspace", json={"workspace_id": str(admin.workspace_id)}
        )
        assert switched.status_code == 200 and switched.json()["workspace"]["role"] == "Analyst"
        client.headers["X-CSRF-Token"] = switched.json()["csrf_token"]
        assert (await client.get(f"{API}/workspaces/current")).json()["id"] == str(
            admin.workspace_id
        )
        # as an Analyst there: may look at analytics, may not create posts
        assert (await client.get(f"{API}/analytics/summary")).status_code == 200
        is_problem(await client.post(f"{API}/posts", json={"content": "x"}), 403, "forbidden")

    async def test_only_the_invited_address_can_accept(
        self, client, links, team, make_user, login_as
    ):
        await client.post(
            f"{API}/workspaces/current/invitations",
            json={"email": "guest@example.com", "role": "Client"},
        )
        token = links["Workspace invitation"][-1][1]
        thief = await make_user("thief@example.com")
        logged_out(client)
        await login_as(thief)
        is_problem(
            await client.post(f"{API}/invitations/accept", json={"token": token}), 403, "forbidden"
        )

    async def test_revoking_an_invitation_kills_the_link(
        self, client, links, team, make_user, login_as
    ):
        created = (
            await client.post(
                f"{API}/workspaces/current/invitations",
                json={"email": "guest@example.com", "role": "Client"},
            )
        ).json()
        token = links["Workspace invitation"][-1][1]
        assert (
            await client.delete(f"{API}/workspaces/current/invitations/{created['id']}")
        ).status_code == 204
        assert (await client.get(f"{API}/workspaces/current/invitations")).json()["items"] == []
        guest = await make_user("guest@example.com")
        logged_out(client)
        await login_as(guest)
        is_problem(
            await client.post(f"{API}/invitations/accept", json={"token": token}),
            422,
            "invalid-token",
        )

    async def test_inviting_a_member_or_with_a_bad_role_is_refused(self, client, team):
        is_problem(
            await client.post(
                f"{API}/workspaces/current/invitations",
                json={"email": "creator@example.com", "role": "Client"},
            ),
            409,
        )
        is_problem(
            await client.post(
                f"{API}/workspaces/current/invitations",
                json={"email": "x@example.com", "role": "Owner"},
            ),
            422,
        )

    async def test_switching_to_a_workspace_you_do_not_belong_to_is_a_404(
        self, client, make_user, login_as
    ):
        me, stranger = await login_as(await make_user()), await make_user()
        body = is_problem(
            await client.put(
                f"{API}/auth/workspace", json={"workspace_id": str(stranger.workspace_id)}
            ),
            404,
        )
        assert body["type"].endswith("not-found")
        assert (await client.get(f"{API}/workspaces/current")).json()["id"] == str(me.workspace_id)


class TestIsolationOverHttp:
    @pytest.fixture
    async def two(self, client, make_user, login_as):
        """Bob's data exists; Alice is the one logged in."""
        bob = await login_as(await make_user("bob@example.com", "Bob"))
        account = (
            await client.post(
                f"{API}/accounts", json={"platform": "Facebook", "account_id": "bob_acct"}
            )
        ).json()
        post = (
            await client.post(
                f"{API}/posts",
                json={"title": "Secret", "content": "bob's draft", "account_ids": [account["id"]]},
            )
        ).json()
        attached = (
            await client.post(
                f"{API}/posts/{post['id']}/media", files={"files": ("b.jpg", JPEG, "image/jpeg")}
            )
        ).json()
        media_id = attached["media"][0]["id"]
        invitation = (
            await client.post(
                f"{API}/workspaces/current/invitations",
                json={"email": "guest@example.com", "role": "Client"},
            )
        ).json()
        logged_out(client)
        alice = await login_as(await make_user("alice@example.com", "Alice"))
        return alice, bob, account, post, media_id, invitation

    async def test_nothing_of_bobs_is_visible_to_alice(self, client, two):
        _, bob, account, post, media_id, invitation = two
        assert (await client.get(f"{API}/posts")).json()["items"] == []
        assert (await client.get(f"{API}/accounts")).json()["items"] == []
        assert (await client.get(f"{API}/workspaces/current/invitations")).json()["items"] == []
        members = (await client.get(f"{API}/workspaces/current/members")).json()["items"]
        assert bob.email not in {m["email"] for m in members}
        for url in (f"/posts/{post['id']}", f"/media/{media_id}"):
            body = is_problem(await client.get(API + url), 404, "not-found")
            assert "bob" not in str(body).lower() and "Secret" not in str(body)

    async def test_nothing_of_bobs_can_be_changed_by_alice(self, client, two):
        _, bob, account, post, media_id, invitation = two
        attempts = [
            client.patch(f"{API}/posts/{post['id']}", json={"title": "hacked"}),
            client.delete(f"{API}/posts/{post['id']}"),
            client.post(f"{API}/posts/{post['id']}/publish"),
            client.post(f"{API}/posts/{post['id']}/retry"),
            client.post(
                f"{API}/posts/{post['id']}/schedule",
                json={"scheduled_at": "2099-01-01T00:00:00+00:00"},
            ),
            client.post(
                f"{API}/posts/{post['id']}/media", files={"files": ("x.jpg", JPEG, "image/jpeg")}
            ),
            client.delete(f"{API}/posts/{post['id']}/media/{media_id}"),
            client.delete(f"{API}/accounts/{account['id']}"),
            client.delete(f"{API}/workspaces/current/invitations/{invitation['id']}"),
            client.patch(
                f"{API}/workspaces/current/members/{bob.user_id}", json={"role": "Client"}
            ),
            client.delete(f"{API}/workspaces/current/members/{bob.user_id}"),
        ]
        for attempt in attempts:
            is_problem(await attempt, 404, "not-found")

    async def test_alice_cannot_post_to_bobs_account(self, client, two):
        _, _, account, *_ = two
        body = is_problem(
            await client.post(
                f"{API}/posts", json={"content": "x", "account_ids": [account["id"]]}
            ),
            422,
        )
        assert body["errors"][0]["field"] == "account_ids"

    async def test_bobs_data_is_all_still_there(self, client, two, login_as, make_user, db_session):
        _, bob, _, post, *_ = two
        logged_out(client)
        await login_as(bob)
        got = (await client.get(f"{API}/posts/{post['id']}")).json()
        assert got["title"] == "Secret" and len(got["media"]) == 1


class TestAnalyticsApi:
    async def test_endpoints_return_real_analytics_and_filter_by_platform_and_date(
        self, client, db_session, team, force_state
    ):
        import datetime as dt

        from backend.app.repositories.analytics import upsert_snapshot
        from backend.app.services import account_service, post_service

        # Empty workspace initially
        empty_summary = (await client.get(f"{API}/analytics/summary")).json()
        assert empty_summary["source"] == "real" and empty_summary["total_posts"] == 0
        assert len((await client.get(f"{API}/analytics/platforms")).json()["items"]) == 6

        owner, *_ = team
        fb = await account_service.connect_account(
            db_session, owner.workspace_id, owner.user_id, "Facebook", "fb-real", "FB"
        )
        tw = await account_service.connect_account(
            db_session, owner.workspace_id, owner.user_id, "Twitter", "tw-real", "TW"
        )
        p1 = await post_service.create_draft(
            db_session, owner.workspace_id, owner.user_id, "First", "hello fb", [fb.id]
        )
        p2 = await post_service.create_draft(
            db_session, owner.workspace_id, owner.user_id, "Second", "hello tw", [tw.id]
        )
        p1 = await force_state(p1.id, "published")
        p2 = await force_state(p2.id, "published")
        p1.published_at = dt.datetime(2026, 11, 10, 12, 0, tzinfo=dt.UTC)
        p2.published_at = dt.datetime(2026, 11, 20, 12, 0, tzinfo=dt.UTC)
        p1.targets[0].platform_post_id = "fb_real_1"
        p2.targets[0].platform_post_id = "tw_real_1"
        await upsert_snapshot(
            db_session,
            "fb_real_1",
            {"likes": 550, "comments": 45, "shares": 10, "reach": 10000},
            dt.datetime(2026, 11, 10, 13, 0, tzinfo=dt.UTC),
        )
        await upsert_snapshot(
            db_session,
            "tw_real_1",
            {"likes": 120, "comments": 10, "shares": 5, "reach": 1000},
            dt.datetime(2026, 11, 20, 13, 0, tzinfo=dt.UTC),
        )
        await db_session.flush()

        summary = (await client.get(f"{API}/analytics/summary")).json()
        assert summary["source"] == "real" and summary["total_posts"] == 2
        assert summary["total_likes"] == 670 and summary["total_comments"] == 55

        facebook = (await client.get(f"{API}/analytics/summary?platform=Facebook")).json()
        assert facebook["total_posts"] == 1 and facebook["total_likes"] == 550

        # Date filter excludes p1 (Nov 10)
        recent = (await client.get(f"{API}/analytics/summary?since=2026-11-15")).json()
        assert recent["total_posts"] == 1 and recent["total_likes"] == 120

        assert len((await client.get(f"{API}/analytics/posts")).json()["items"]) == 2
        trending = (await client.get(f"{API}/analytics/trending?limit=2&days=60")).json()["items"]
        assert (
            len(trending) == 2 and trending[0]["engagement_rate"] >= trending[1]["engagement_rate"]
        )
        assert {t["content_summary"] for t in trending} == {"First", "Second"}
        details = (await client.get(f"{API}/analytics/posts/fb_real_1")).json()
        assert details["source"] == "real" and details["metrics"]["likes"] == 550
        assert len(details["history"]) == 1

    async def test_unknown_post_is_404(self, client, team):
        is_problem(await client.get(f"{API}/analytics/posts/nope"), 404, "not-found")

    async def test_exports(self, client, db_session, team, force_state):
        import datetime as dt

        from backend.app.repositories.analytics import upsert_snapshot
        from backend.app.services import account_service, post_service

        owner, *_ = team
        fb = await account_service.connect_account(
            db_session, owner.workspace_id, owner.user_id, "Facebook", "fb-exp", "FB"
        )
        p1 = await post_service.create_draft(
            db_session, owner.workspace_id, owner.user_id, "Exp", "hello", [fb.id]
        )
        p1 = await force_state(p1.id, "published")
        p1.published_at = dt.datetime(2026, 11, 15, 12, 0, tzinfo=dt.UTC)
        p1.targets[0].platform_post_id = "fb_exp_1"
        await upsert_snapshot(
            db_session,
            "fb_exp_1",
            {"likes": 10, "comments": 2, "shares": 1, "reach": 100},
            dt.datetime(2026, 11, 15, 13, 0, tzinfo=dt.UTC),
        )
        await db_session.flush()

        csv = await client.get(f"{API}/analytics/export.csv")
        assert csv.headers["content-type"].startswith("text/csv")
        assert "attachment" in csv.headers["content-disposition"] and csv.text.startswith(
            "Post ID,Platform"
        )
        assert csv.text.count("\n") == 2  # a header and one post
        pdf = await client.get(f"{API}/analytics/export.pdf")
        assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")

        # Background export job via HTTP
        job_res = await client.post(f"{API}/analytics/exports", json={"format": "pdf"})
        assert job_res.status_code == 202
        job_id = job_res.json()["job_id"]
        status_res = await client.get(f"{API}/analytics/exports/{job_id}")
        assert status_res.status_code == 200 and status_res.json()["status"] == "ready"
        dl = await client.get(status_res.json()["download_url"])
        assert dl.status_code == 200 and dl.content.startswith(b"%PDF")

    async def test_limit_is_validated(self, client, team):
        is_problem(await client.get(f"{API}/analytics/trending?limit=0"), 422)
