"""The API as a whole: OpenAPI document, error handling, headers, startup, and the
full flow through the API alone."""

import json
from pathlib import Path

import pytest

from backend.app.core import settings as settings_module
from backend.app.main import API_PREFIX, app
from tests.api.test_auth_api import is_problem, register_and_verify
from tests.conftest import API, GOOD_PASSWORD

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 64
FILE_RESPONSES = {"image/*", "video/*", "text/csv", "application/pdf", "text/event-stream"}


def operations():
    spec = app.openapi()
    for path, item in spec["paths"].items():
        for method, op in item.items():
            yield path, method.upper(), op


class TestOpenApi:
    def test_the_document_is_served(self):
        spec = app.openapi()
        assert spec["info"]["title"] == "SMMS API" and spec["openapi"].startswith("3.")
        assert set(spec["components"]["securitySchemes"]) == {"cookieAuth", "csrfHeader"}

    async def test_docs_and_the_spec_are_served_over_http(self, client):
        assert (await client.get("/openapi.json")).json()["info"]["title"] == "SMMS API"
        assert "swagger" in (await client.get("/docs")).text.lower()
        assert (await client.get("/redoc")).status_code == 200

    def test_every_endpoint_has_a_typed_success_response(self):
        """No endpoint may answer with an undescribed JSON blob: each success response is
        a named schema, an empty 204, or a declared file download."""
        untyped = []
        for path, method, op in operations():
            successes = {c: r for c, r in op["responses"].items() if c.startswith("2")}
            if not successes:
                untyped.append(f"{method} {path}: no success response")
                continue
            for code, response in successes.items():
                content = response.get("content", {})
                if code == "204" and not content:
                    continue
                if FILE_RESPONSES & set(content):
                    continue
                schema = content.get("application/json", {}).get("schema", {})
                if "$ref" not in schema:
                    untyped.append(f"{method} {path} {code}: {schema or 'no schema'}")
        assert untyped == []

    def test_every_secured_endpoint_documents_its_errors(self):
        missing = []
        for path, method, op in operations():
            if path.startswith(API_PREFIX) and op.get("security"):
                if "401" not in op["responses"]:
                    missing.append(f"{method} {path}")
        assert missing == []

    def test_errors_are_documented_as_problem_details(self):
        spec = app.openapi()
        assert "ProblemDetails" in spec["components"]["schemas"]
        _, _, op = next(o for o in operations() if o[0].endswith("/auth/login"))
        assert op["responses"]["401"]["content"]["application/json"]["schema"]["$ref"].endswith(
            "ProblemDetails"
        )

    def test_operation_ids_are_unique_and_follow_the_pattern(self):
        ids = [op["operationId"] for _, _, op in operations()]
        assert len(ids) == len(set(ids))
        assert "posts_schedule_post" in ids and "auth_login" in ids

    def test_every_endpoint_has_a_summary_and_a_tag(self):
        bare = [
            f"{m} {p}" for p, m, op in operations() if not op.get("summary") or not op.get("tags")
        ]
        assert bare == []

    def test_the_committed_snapshot_matches_the_code(self):
        """docs/openapi.json is what the web client is generated from. If this fails
        after an intended API change, run `uv run python scripts/export_openapi.py`."""
        committed = Path("docs/openapi.json").read_text(encoding="utf-8")
        current = json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        assert committed == current


class TestErrorHandling:
    async def test_an_unknown_path_is_a_404_problem(self, client):
        body = is_problem(await client.get(f"{API}/nothing-here"), 404, "not-found")
        assert body["instance"] == f"{API}/nothing-here"

    async def test_a_wrong_method_is_a_405_problem_and_keeps_the_allow_header(self, client):
        response = await client.delete(f"{API}/auth/login")
        is_problem(response, 405)
        assert "POST" in response.headers["allow"]

    async def test_a_crash_is_a_generic_500_problem_that_leaks_nothing(self, client):
        async def boom() -> None:
            raise RuntimeError("secret internal detail: password=hunter2")

        app.add_api_route("/__boom", boom, methods=["GET"])
        # Routes added after start-up land behind the web interface's catch-all; go first.
        app.router.routes.insert(0, app.router.routes.pop())
        try:
            response = await client.get("/__boom")
        finally:
            app.router.routes.pop(0)
        body = is_problem(response, 500, "internal-error")
        assert "hunter2" not in response.text and "RuntimeError" not in response.text
        assert "Traceback" not in response.text and body["request_id"]

    async def test_every_error_carries_a_request_id_matching_the_header(self, client):
        response = await client.get(f"{API}/users/me")
        assert response.json()["request_id"] == response.headers["x-request-id"]

    async def test_a_failed_request_changes_nothing(self, client, make_user, login_as, db_session):
        """A request that ends in an error is rolled back: here the post is created, then
        the account check fails, so no half-made post may remain."""
        from sqlalchemy import func, select

        from backend.app.models import Post

        await login_as(await make_user())
        before = await db_session.scalar(select(func.count()).select_from(Post))
        bad = await client.post(
            f"{API}/posts",
            json={"content": "x", "account_ids": ["00000000-0000-0000-0000-000000000000"]},
        )
        assert bad.status_code == 422
        assert await db_session.scalar(select(func.count()).select_from(Post)) == before


class TestMiddlewareAndHealth:
    async def test_health_and_readiness(self, client):
        assert (await client.get("/health")).json() == {"status": "ok"}
        assert (await client.get("/ready")).json() == {"status": "ready"}

    async def test_readiness_is_a_503_problem_when_the_database_is_down(self, client, monkeypatch):
        from backend.app.core import db

        def broken():
            raise ConnectionError("db is down")

        monkeypatch.setattr(db, "get_session_factory", broken)
        is_problem(await client.get("/ready"), 503, "service-unavailable")

    async def test_security_headers_on_every_response(self, client):
        for response in (await client.get("/health"), await client.get(f"{API}/users/me")):
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["x-frame-options"] == "DENY"
            assert response.headers["referrer-policy"] == "same-origin"
            assert response.headers["cache-control"] == "no-store"

    async def test_request_ids_are_unique_and_never_taken_from_the_client(self, client):
        a = await client.get("/health", headers={"X-Request-ID": "forged-id"})
        b = await client.get("/health")
        assert (
            a.headers["x-request-id"] != "forged-id"
            and a.headers["x-request-id"] != b.headers["x-request-id"]
        )

    async def test_no_cors_headers_are_offered_to_other_sites(self, client):
        response = await client.options(
            f"{API}/auth/login",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
        assert "access-control-allow-origin" not in response.headers


class TestStartup:
    async def test_a_bad_environment_stops_startup_with_a_message_naming_the_setting(
        self, monkeypatch
    ):
        monkeypatch.setenv("SMMS_SECRET_KEY", "too-short")
        settings_module.reset_settings_cache()
        try:
            with pytest.raises(Exception, match="secret_key"):
                async with app.router.lifespan_context(app):
                    pass
        finally:
            monkeypatch.undo()
            settings_module.reset_settings_cache()


class TestFullFlowThroughTheApiAlone:
    async def test_register_login_draft_schedule_list(self, client, links):
        """The acceptance flow: nothing but HTTP calls to the API."""
        await register_and_verify(client, links, "flow@example.com")
        login = await client.post(
            f"{API}/auth/login", json={"email": "flow@example.com", "password": GOOD_PASSWORD}
        )
        assert login.status_code == 200
        client.headers["X-CSRF-Token"] = login.json()["csrf_token"]

        account = (
            await client.post(
                f"{API}/accounts",
                json={
                    "platform": "Facebook",
                    "account_id": "flow_page",
                    "display_name": "Flow Page",
                },
            )
        ).json()
        draft = (
            await client.post(
                f"{API}/posts",
                json={"title": "Launch", "content": "Hello world", "account_ids": [account["id"]]},
            )
        ).json()
        with_media = (
            await client.post(
                f"{API}/posts/{draft['id']}/media", files={"files": ("pic.jpg", JPEG, "image/jpeg")}
            )
        ).json()
        assert with_media["media"][0]["filename"] == "pic.jpg"

        scheduled = await client.post(
            f"{API}/posts/{draft['id']}/schedule",
            json={"scheduled_at": "2099-06-01T09:30:00+05:30"},
        )
        assert scheduled.status_code == 200 and scheduled.json()["status"] == "scheduled"

        listed = (await client.get(f"{API}/posts?status=scheduled")).json()["items"]
        assert [p["id"] for p in listed] == [draft["id"]]
        assert listed[0]["targets"][0]["display_name"] == "Flow Page"
        assert (await client.get(f"{API}/workspaces/current/summary")).json()["scheduled"] == 1

        assert (await client.post(f"{API}/auth/logout")).status_code == 204
        client.cookies.clear()
        is_problem(await client.get(f"{API}/posts"), 401, "unauthorized")
