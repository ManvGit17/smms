"""Posts, media and accounts over HTTP."""

import datetime as dt
import uuid

import pytest

from tests.api.test_auth_api import is_problem
from tests.conftest import API

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
HTML = b"<html><script>alert(1)</script></html>"


def in_hours(hours: int) -> str:
    return (dt.datetime.now(dt.UTC) + dt.timedelta(hours=hours)).isoformat()


@pytest.fixture
async def ready(client, make_user, login_as):
    """A logged-in Admin with one connected account."""
    person = await login_as(await make_user())
    account = (
        await client.post(f"{API}/accounts", json={"platform": "Facebook", "account_id": "fb_1"})
    ).json()
    return person, account


async def new_post(client, account, content="Hello", **extra):
    response = await client.post(
        f"{API}/posts",
        json={"title": "T", "content": content, "account_ids": [account["id"]], **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


def upload(data=JPEG, name="a.jpg", mime="image/jpeg"):
    return {"files": [("files", (name, data, mime))]}


class TestLifecycle:
    async def test_create_edit_attach_schedule_publish_retry(self, client, ready, force_state):
        _, account = ready
        post = await new_post(client, account, "First draft")
        assert post["status"] == "draft" and post["targets"][0]["platform"] == "Facebook"
        assert set(post) == {
            "id", "title", "content", "status", "scheduled_at", "published_at", "message",
            "targets", "media", "created_at", "updated_at",
        }  # fmt: skip

        edited = (
            await client.patch(f"{API}/posts/{post['id']}", json={"content": "Edited"})
        ).json()
        assert edited["content"] == "Edited" and edited["title"] == "T"

        with_media = await client.post(f"{API}/posts/{post['id']}/media", **upload())
        assert with_media.status_code == 201
        media = with_media.json()["media"][0]
        assert media["filename"] == "a.jpg" and media["mime"] == "image/jpeg"
        assert media["url"] == f"/api/v1/media/{media['id']}"

        when = in_hours(24)
        scheduled = (
            await client.post(f"{API}/posts/{post['id']}/schedule", json={"scheduled_at": when})
        ).json()
        assert (
            scheduled["status"] == "scheduled"
            and scheduled["scheduled_at"].endswith("Z")
            or "+00:00" in scheduled["scheduled_at"]
        )

        queued = await client.post(f"{API}/posts/{post['id']}/publish")
        assert queued.status_code == 202 and queued.json()["status"] == "queued"
        await force_state(uuid.UUID(post["id"]), "failed", "boom")
        failed = (await client.get(f"{API}/posts/{post['id']}")).json()
        assert failed["status"] == "failed" and failed["targets"][0]["error"] == "boom"
        retried = await client.post(f"{API}/posts/{post['id']}/retry")
        assert retried.status_code == 202 and retried.json()["status"] == "queued"
        assert retried.json()["targets"][0]["attempt_count"] == 1

    async def test_delete_a_draft(self, client, ready):
        _, account = ready
        post = await new_post(client, account)
        assert (await client.delete(f"{API}/posts/{post['id']}")).status_code == 204
        is_problem(await client.get(f"{API}/posts/{post['id']}"), 404, "not-found")

    async def test_states_that_do_not_allow_an_action_are_409(self, client, ready):
        _, account = ready
        post = await new_post(client, account)
        is_problem(await client.post(f"{API}/posts/{post['id']}/retry"), 409, "conflict")
        await client.post(f"{API}/posts/{post['id']}/publish")
        for call in (
            client.delete(f"{API}/posts/{post['id']}"),
            client.patch(f"{API}/posts/{post['id']}", json={"title": "x"}),
            client.post(f"{API}/posts/{post['id']}/schedule", json={"scheduled_at": in_hours(5)}),
        ):
            is_problem(await call, 409, "conflict")

    async def test_scheduling_rules(self, client, ready):
        _, account = ready
        post = await new_post(client, account)
        url = f"{API}/posts/{post['id']}/schedule"
        body = is_problem(await client.post(url, json={"scheduled_at": "2030-01-01T10:00:00"}), 422)
        assert body["errors"][0]["field"] == "scheduled_at"  # a time with no offset is refused
        body = is_problem(await client.post(url, json={"scheduled_at": in_hours(-2)}), 422)
        assert "future" in body["detail"]
        empty = await client.post(f"{API}/posts", json={"content": ""})
        is_problem(
            await client.post(
                f"{API}/posts/{empty.json()['id']}/schedule", json={"scheduled_at": in_hours(3)}
            ),
            422,
        )

    async def test_the_time_offset_is_honoured_and_stored_as_utc(self, client, ready):
        _, account = ready
        post = await new_post(client, account)
        local = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))) + dt.timedelta(
            days=3
        )
        local = local.replace(hour=10, minute=0, second=0, microsecond=0)
        stored = (
            await client.post(
                f"{API}/posts/{post['id']}/schedule", json={"scheduled_at": local.isoformat()}
            )
        ).json()
        when = dt.datetime.fromisoformat(stored["scheduled_at"])
        assert when.utcoffset() == dt.timedelta(0) and (when.hour, when.minute) == (4, 30)

    async def test_bad_ids_and_unknown_posts(self, client, ready):
        is_problem(await client.get(f"{API}/posts/not-a-uuid"), 422, "validation-failed")
        is_problem(
            await client.get(f"{API}/posts/00000000-0000-0000-0000-000000000000"), 404, "not-found"
        )

    async def test_unknown_account_is_a_422_naming_the_field(self, client, ready):
        body = is_problem(
            await client.post(
                f"{API}/posts",
                json={"content": "x", "account_ids": ["00000000-0000-0000-0000-000000000000"]},
            ),
            422,
        )
        assert body["errors"][0]["field"] == "account_ids"

    async def test_oversized_text_is_refused(self, client, ready):
        is_problem(
            await client.post(f"{API}/posts", json={"content": "x" * 10_001}),
            422,
            "validation-failed",
        )


class TestMedia:
    async def test_download_returns_the_exact_bytes_with_safe_headers(self, client, ready):
        _, account = ready
        post = await new_post(client, account)
        attached = (await client.post(f"{API}/posts/{post['id']}/media", **upload())).json()
        response = await client.get(attached["media"][0]["url"])
        assert response.status_code == 200 and response.content == JPEG
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "private" in response.headers["cache-control"]

    async def test_html_disguised_as_an_image_is_refused(self, client, ready, storage):
        _, account = ready
        post = await new_post(client, account)
        response = await client.post(f"{API}/posts/{post['id']}/media", **upload(HTML, "cat.jpg"))
        body = is_problem(response, 422, "upload-rejected")
        assert "not an allowed file" in body["detail"] and storage.objects == {}

    async def test_the_extension_must_match(self, client, ready):
        _, account = ready
        post = await new_post(client, account)
        is_problem(
            await client.post(f"{API}/posts/{post['id']}/media", **upload(PNG, "pic.jpg")),
            422,
            "upload-rejected",
        )

    async def test_one_bad_file_rejects_the_whole_request(self, client, ready, storage):
        _, account = ready
        post = await new_post(client, account)
        files = {
            "files": [
                ("files", ("a.jpg", JPEG, "image/jpeg")),
                ("files", ("b.png", HTML, "image/png")),
            ]
        }
        is_problem(
            await client.post(f"{API}/posts/{post['id']}/media", **files), 422, "upload-rejected"
        )
        assert storage.objects == {}

    async def test_no_file_is_a_422(self, client, ready):
        _, account = ready
        post = await new_post(client, account)
        is_problem(await client.post(f"{API}/posts/{post['id']}/media"), 422, "validation-failed")

    async def test_the_size_cap_is_enforced_while_reading(self, client, ready, monkeypatch):
        _, account = ready
        post = await new_post(client, account)
        monkeypatch.setattr("backend.app.api.routers.posts.MAX_UPLOAD_BYTES", 1024)
        response = await client.post(
            f"{API}/posts/{post['id']}/media", **upload(JPEG + b"\x00" * 4096)
        )
        is_problem(response, 413, "payload-too-large")

    async def test_a_huge_declared_body_is_refused_before_it_is_read(
        self, client, ready, monkeypatch
    ):
        _, account = ready
        post = await new_post(client, account)
        monkeypatch.setattr("backend.app.main.MAX_BODY_BYTES", 512)
        response = await client.post(
            f"{API}/posts/{post['id']}/media", **upload(JPEG + b"\x00" * 4096)
        )
        is_problem(response, 413, "payload-too-large")

    async def test_remove_one_file(self, client, ready, storage):
        _, account = ready
        post = await new_post(client, account)
        attached = (await client.post(f"{API}/posts/{post['id']}/media", **upload())).json()
        media_id = attached["media"][0]["id"]
        after = await client.delete(f"{API}/posts/{post['id']}/media/{media_id}")
        assert after.status_code == 200 and after.json()["media"] == []
        is_problem(await client.delete(f"{API}/posts/{post['id']}/media/{media_id}"), 404)

    async def test_deleting_a_post_deletes_its_files_from_storage(self, client, ready, storage):
        _, account = ready
        post = await new_post(client, account)
        await client.post(f"{API}/posts/{post['id']}/media", **upload())
        assert len(storage.objects) == 1
        await client.delete(f"{API}/posts/{post['id']}")
        assert storage.objects == {}

    async def test_unknown_media_is_404(self, client, ready):
        is_problem(
            await client.get(f"{API}/media/00000000-0000-0000-0000-000000000000"), 404, "not-found"
        )


class TestListing:
    async def test_cursor_paging_covers_every_post_once(self, client, ready):
        _, account = ready
        created = [(await new_post(client, account, f"post {i}"))["id"] for i in range(7)]
        seen, cursor = [], None
        for _ in range(10):
            url = f"{API}/posts?limit=3" + (f"&cursor={cursor}" if cursor else "")
            page = (await client.get(url)).json()
            assert set(page) == {"items", "next_cursor"} and len(page["items"]) <= 3
            seen += [p["id"] for p in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert seen == list(reversed(created))

    async def test_the_last_page_has_no_cursor(self, client, ready):
        _, account = ready
        await new_post(client, account)
        assert (await client.get(f"{API}/posts?limit=5")).json()["next_cursor"] is None

    @pytest.mark.parametrize(
        "query",
        ["limit=0", "limit=101", "limit=abc", "cursor=garbage", "sort=random", "status=nope"],
    )
    async def test_bad_query_parameters_are_422_problems(self, client, ready, query):
        is_problem(await client.get(f"{API}/posts?{query}"), 422)

    async def test_filter_by_status_and_sort_scheduled_soonest_first(self, client, ready):
        _, account = ready
        for hours in (9, 2, 5):
            post = await new_post(client, account, f"in {hours}h")
            await client.post(
                f"{API}/posts/{post['id']}/schedule", json={"scheduled_at": in_hours(hours)}
            )
        await new_post(client, account, "still a draft")
        page = (await client.get(f"{API}/posts?status=scheduled&sort=scheduled_asc")).json()
        assert [p["content"] for p in page["items"]] == ["in 2h", "in 5h", "in 9h"]
        both = (await client.get(f"{API}/posts?status=scheduled&status=draft")).json()
        assert len(both["items"]) == 4

    async def test_a_cursor_for_one_sort_order_is_refused_for_another(self, client, ready):
        _, account = ready
        for i in range(3):
            post = await new_post(client, account, str(i))
            await client.post(
                f"{API}/posts/{post['id']}/schedule", json={"scheduled_at": in_hours(i + 1)}
            )
        cursor = (await client.get(f"{API}/posts?limit=1&sort=scheduled_asc")).json()["next_cursor"]
        is_problem(await client.get(f"{API}/posts?sort=created_desc&cursor={cursor}"), 422)


class TestAccountsApi:
    async def test_connect_list_and_disconnect(self, client, ready):
        _, account = ready
        assert set(account) == {
            "id",
            "platform",
            "account_id",
            "display_name",
            "status",
            "instance_url",
            "needs_reauth_reason",
            "created_at",
        }
        page = (await client.get(f"{API}/accounts")).json()
        assert [a["id"] for a in page["items"]] == [account["id"]]
        assert (await client.delete(f"{API}/accounts/{account['id']}")).status_code == 204
        assert (await client.get(f"{API}/accounts")).json()["items"] == []
        is_problem(await client.delete(f"{API}/accounts/{account['id']}"), 404)

    async def test_duplicate_is_409_and_the_oauth_check_is_422(self, client, ready):
        is_problem(
            await client.post(
                f"{API}/accounts", json={"platform": "Facebook", "account_id": "fb_1"}
            ),
            409,
            "conflict",
        )
        body = is_problem(
            await client.post(
                f"{API}/accounts", json={"platform": "Twitter", "account_id": "will_fail"}
            ),
            422,
        )
        assert body["errors"][0]["field"] == "account_id"

    async def test_unknown_platform_is_422(self, client, ready):
        is_problem(
            await client.post(f"{API}/accounts", json={"platform": "MySpace", "account_id": "abc"}),
            422,
        )

    async def test_bulk_connect_reports_each_outcome(self, client, ready):
        response = await client.post(
            f"{API}/accounts/bulk",
            json={
                "platform": "Twitter",
                "account_ids": ["new_one", "fb_1_dup", "will_fail", "new_one"],
            },
        )
        body = response.json()
        assert response.status_code == 200
        assert sorted(a["account_id"] for a in body["connected"]) == ["fb_1_dup", "new_one"]
        assert [s["account_id"] for s in body["skipped"]] == ["will_fail"]

    async def test_accounts_are_paged(self, client, ready):
        for i in range(4):
            await client.post(
                f"{API}/accounts", json={"platform": "Twitter", "account_id": f"acct_{i}"}
            )
        first = (await client.get(f"{API}/accounts?limit=3")).json()
        second = (await client.get(f"{API}/accounts?limit=3&cursor={first['next_cursor']}")).json()
        ids = [a["id"] for a in first["items"] + second["items"]]
        assert len(ids) == 5 and len(set(ids)) == 5 and second["next_cursor"] is None
