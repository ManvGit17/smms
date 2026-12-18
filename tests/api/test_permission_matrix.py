"""Every endpoint against every role.

Each endpoint is listed with the permission it requires. For each role, the call must be
refused with 403 when the role lacks the permission, and must get past the permission
check (any answer but 401 or 403) when it has it. A final test fails if a route exists
that is not classified here, so nobody can add an endpoint and forget to protect it.
"""

import uuid

import pytest

from backend.app.core.permissions import ALL_ROLES, Permission, has_permission
from backend.app.main import API_PREFIX, app
from backend.app.services import workspace_service
from tests.conftest import API, principal_of

ID = str(uuid.uuid4())  # an id that exists nowhere: allowed callers get 404, not 403
JSON = {"json": {}}
FILES = {"files": {"files": ("a.jpg", b"\xff\xd8\xff\xe0" + b"0" * 40, "image/jpeg")}}

# (method, path, permission needed, request options)
PROTECTED: list[tuple[str, str, Permission, dict]] = [
    ("GET", "/workspaces/current/summary", Permission.VIEW_WORKSPACE, {}),
    ("GET", "/workspaces/current/members", Permission.VIEW_WORKSPACE, {}),
    ("GET", "/accounts", Permission.VIEW_WORKSPACE, {}),
    ("GET", "/posts", Permission.VIEW_WORKSPACE, {}),
    ("GET", f"/posts/{ID}", Permission.VIEW_WORKSPACE, {}),
    ("GET", f"/media/{ID}", Permission.VIEW_WORKSPACE, {}),
    ("POST", "/posts", Permission.EDIT_POSTS, {"json": {"content": "x"}}),
    ("PATCH", f"/posts/{ID}", Permission.EDIT_POSTS, {"json": {"title": "x"}}),
    ("DELETE", f"/posts/{ID}", Permission.EDIT_POSTS, {}),
    ("POST", f"/posts/{ID}/schedule", Permission.EDIT_POSTS, {"json": {"scheduled_at": "2099-01-01T00:00:00+00:00"}}),
    ("POST", f"/posts/{ID}/publish", Permission.EDIT_POSTS, {}),
    ("POST", f"/posts/{ID}/retry", Permission.EDIT_POSTS, {}),
    ("POST", f"/posts/{ID}/targets/{ID}/resolve", Permission.EDIT_POSTS, {"posted": True}),
    ("POST", f"/posts/{ID}/media", Permission.EDIT_POSTS, FILES),
    ("DELETE", f"/posts/{ID}/media/{ID}", Permission.EDIT_POSTS, {}),
    ("GET", "/transcription/config", Permission.EDIT_POSTS, {}),
    ("POST", "/transcription/upload", Permission.EDIT_POSTS, {"files": {"file": ("a.wav", b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x40\x1f\x00\x00\x80\x3e\x00\x00\x02\x00\x10\x00data\x00\x00\x00\x00", "audio/wav")}}),
    ("GET", f"/transcription/{ID}", Permission.EDIT_POSTS, {}),
    ("POST", "/composer/adapt", Permission.EDIT_POSTS, {"json": {"transcript": "hello world", "platforms": ["Twitter"]}}),
    ("POST", "/accounts", Permission.MANAGE_ACCOUNTS, {"json": {"platform": "Twitter", "account_id": "matrix_acct"}}),
    ("POST", "/accounts/bulk", Permission.MANAGE_ACCOUNTS, {"json": {"platform": "Twitter", "account_ids": ["matrix_b"]}}),
    ("GET", "/accounts/connect/Mastodon", Permission.MANAGE_ACCOUNTS, {}),
    ("GET", "/accounts/callback/Mastodon", Permission.MANAGE_ACCOUNTS, {}),
    ("POST", "/accounts/bluesky", Permission.MANAGE_ACCOUNTS, {"json": {"handle": "alice.bsky.social", "app_password": "xxxx-xxxx-xxxx-xxxx"}}),
    ("DELETE", f"/accounts/{ID}", Permission.MANAGE_ACCOUNTS, {}),
    ("GET", "/analytics/platforms", Permission.VIEW_ANALYTICS, {}),
    ("GET", "/analytics/summary", Permission.VIEW_ANALYTICS, {}),
    ("GET", "/analytics/posts", Permission.VIEW_ANALYTICS, {}),
    ("GET", "/analytics/posts/fb_post_1", Permission.VIEW_ANALYTICS, {}),
    ("GET", "/analytics/trending", Permission.VIEW_ANALYTICS, {}),
    ("GET", "/analytics/export.csv", Permission.VIEW_ANALYTICS, {}),
    ("GET", "/analytics/export.pdf", Permission.VIEW_ANALYTICS, {}),
    ("POST", "/analytics/exports", Permission.VIEW_ANALYTICS, {"json": {"format": "csv"}}),
    ("GET", f"/analytics/exports/{ID}", Permission.VIEW_ANALYTICS, {}),
    ("GET", f"/analytics/exports/{ID}/download", Permission.VIEW_ANALYTICS, {}),
    ("PATCH", f"/workspaces/current/members/{ID}", Permission.MANAGE_MEMBERS, {"json": {"role": "Client"}}),
    ("DELETE", f"/workspaces/current/members/{ID}", Permission.MANAGE_MEMBERS, {}),
    ("POST", "/workspaces/current/invitations", Permission.MANAGE_MEMBERS, {"json": {"email": "x@example.com", "role": "Client"}}),
    ("GET", "/workspaces/current/invitations", Permission.MANAGE_MEMBERS, {}),
    ("DELETE", f"/workspaces/current/invitations/{ID}", Permission.MANAGE_MEMBERS, {}),
]  # fmt: skip

# Need a login but no particular role: anyone in the workspace may use them.
ANY_LOGGED_IN = [
    ("GET", "/workspaces"), ("GET", "/workspaces/current"), ("GET", "/users/me"),
    ("PATCH", "/users/me"), ("GET", "/auth/session"), ("PUT", "/auth/workspace"),
    ("POST", "/auth/change-password"), ("POST", "/invitations/accept"),
]  # fmt: skip

# Work without logging in (they protect themselves another way: rate limits, signed links).
# A stream never finishes, so it cannot go through the loop above; tests/api/test_events_api.py
# checks it (login needed, any member may listen).
STREAMS = [("GET", "/events")]

PUBLIC = [
    ("POST", "/auth/register"), ("POST", "/auth/verify-email"), ("POST", "/auth/resend-verification"),
    ("POST", "/auth/login"), ("POST", "/auth/refresh"), ("POST", "/auth/logout"),
    ("POST", "/auth/forgot-password"), ("POST", "/auth/reset-password"),
]  # fmt: skip


async def as_role(client, db_session, make_user, login_as, role):
    """Log in as a member of the admin's workspace with the given role."""
    owner = await make_user()
    member = await make_user()
    await workspace_service.add_member(db_session, owner.workspace_id, member.email, role, None)
    await login_as(member, workspace_id=owner.workspace_id)
    return owner, member


def request_args(options):
    return {k: v for k, v in options.items() if k in ("json", "files")}


@pytest.mark.parametrize("role", ALL_ROLES)
async def test_every_protected_endpoint_obeys_the_table(
    client, db_session, make_user, login_as, role
):
    await as_role(client, db_session, make_user, login_as, role)
    wrong = []
    for method, path, permission, options in PROTECTED:
        response = await client.request(method, API + path, **request_args(options))
        if has_permission(role, permission):
            if response.status_code in (401, 403):
                wrong.append(
                    f"{role} should be allowed {method} {path}, got {response.status_code}"
                )
        elif response.status_code != 403:
            wrong.append(
                f"{role} should be refused {method} {path} with 403, got {response.status_code}"
            )
    assert wrong == []


@pytest.mark.parametrize("role", ALL_ROLES)
async def test_a_refusal_is_a_problem_document_that_names_the_role(
    client, db_session, make_user, login_as, role
):
    await as_role(client, db_session, make_user, login_as, role)
    for method, path, permission, options in PROTECTED:
        if not has_permission(role, permission):
            response = await client.request(method, API + path, **request_args(options))
            body = response.json()
            assert body["type"] == "urn:smms:problem:forbidden" and role in body["detail"]
            return
    pytest.skip(f"{role} may do everything")


async def test_every_protected_endpoint_needs_a_login(client):
    for method, path, _permission, options in PROTECTED:
        response = await client.request(method, API + path, **request_args(options))
        assert response.status_code == 401, f"{method} {path} answered {response.status_code}"


@pytest.mark.parametrize("role", ALL_ROLES)
async def test_account_wide_endpoints_work_for_every_role(
    client, db_session, make_user, login_as, role
):
    await as_role(client, db_session, make_user, login_as, role)
    for method, path in ANY_LOGGED_IN:
        response = await client.request(method, API + path, json={})
        assert response.status_code not in (401, 403), (
            f"{role} {method} {path}: {response.status_code}"
        )


async def test_account_wide_endpoints_need_a_login(client):
    for method, path in ANY_LOGGED_IN:
        assert (await client.request(method, API + path, json={})).status_code == 401, path


async def test_every_route_is_classified(client):
    """Adding an endpoint without deciding who may call it fails here."""
    known = {(m, API + p) for m, p, *_ in PROTECTED} | {(m, API + p) for m, p in ANY_LOGGED_IN}
    known |= {(m, API + p) for m, p in PUBLIC} | {(m, API + p) for m, p in STREAMS}
    unclassified = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith(API_PREFIX):
            continue
        for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
            normalised = path
            for name in (
                "post_id",
                "media_id",
                "account_id",
                "user_id",
                "invitation_id",
                "asset_id",
                "job_id",
            ):
                normalised = normalised.replace("{" + name + "}", ID)
            normalised = normalised.replace("{post_identifier}", "fb_post_1")
            normalised = normalised.replace("{platform}", "Mastodon")
            if (method, normalised) not in known:
                unclassified.append(f"{method} {path}")
    assert unclassified == [], (
        f"classify these routes in tests/api/test_permission_matrix.py: {unclassified}"
    )


async def test_the_workspace_check_uses_the_current_role_not_the_one_at_login(
    client, db_session, make_user, login_as
):
    """A demotion takes effect on the very next request, even with a valid access token."""
    owner, member = await as_role(client, db_session, make_user, login_as, "Creator")
    assert (await client.post(f"{API}/posts", json={"content": "x"})).status_code == 201
    await workspace_service.change_role(db_session, principal_of(owner), member.user_id, "Client")
    assert (await client.post(f"{API}/posts", json={"content": "x"})).status_code == 403
    await workspace_service.remove_member(db_session, principal_of(owner), member.user_id)
    assert (await client.get(f"{API}/posts")).status_code == 401  # no longer a member at all
