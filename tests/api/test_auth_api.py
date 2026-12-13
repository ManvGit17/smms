"""The /auth endpoints over HTTP: sign-up, verification, login, sessions, CSRF, passwords."""

import pytest
from sqlalchemy import func, select

from backend.app.models import User
from tests.conftest import API, GOOD_PASSWORD

NEW_PASSWORD = "a brand new long passphrase"


def is_problem(response, status: int, slug: str | None = None) -> dict:
    """Every error must be RFC 9457 problem details with the same fields."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert {"type", "title", "status", "detail", "instance", "request_id"} <= set(body)
    assert body["status"] == status and body["type"].startswith("urn:smms:problem:")
    if slug:
        assert body["type"] == f"urn:smms:problem:{slug}"
    return body


async def register(client, email="new@example.com", password=GOOD_PASSWORD, name="New"):
    return await client.post(
        f"{API}/auth/register", json={"email": email, "password": password, "name": name}
    )


async def register_and_verify(client, links, email="new@example.com"):
    assert (await register(client, email)).status_code == 202
    token = links["Email verification"][-1][1]
    assert (await client.post(f"{API}/auth/verify-email", json={"token": token})).status_code == 200


async def login(client, email="new@example.com", password=GOOD_PASSWORD):
    return await client.post(f"{API}/auth/login", json={"email": email, "password": password})


class TestSignUpAndVerification:
    async def test_the_whole_journey(self, client, links):
        response = await register(client)
        assert response.status_code == 202
        assert (await login(client)).status_code == 403  # not verified yet
        token = links["Email verification"][0][1]
        assert (
            await client.post(f"{API}/auth/verify-email", json={"token": token})
        ).status_code == 200
        response = await login(client)
        assert response.status_code == 200
        body = response.json()
        assert body["user"]["email_verified"] is True
        assert (
            body["workspace"]["role"] == "Admin" and body["workspace"]["name"] == "New's workspace"
        )
        assert body["csrf_token"]

    async def test_registration_answers_identically_for_new_and_existing_emails(
        self, client, links, make_user, db_session
    ):
        await make_user("taken@example.com")
        before = await db_session.scalar(select(func.count()).select_from(User))
        taken = await register(client, "taken@example.com")
        fresh = await register(client, "fresh@example.com")
        assert (taken.status_code, taken.json()) == (fresh.status_code, fresh.json())
        assert set(taken.headers) - {"x-request-id", "content-length"} == set(fresh.headers) - {
            "x-request-id",
            "content-length",
        }
        assert await db_session.scalar(select(func.count()).select_from(User)) == before + 1
        assert [e for e, _ in links["Email verification"]] == [
            "fresh@example.com"
        ]  # only the new one

    async def test_a_weak_password_is_a_422_with_the_field_named(self, client):
        body = is_problem(await register(client, password="short"), 422, "validation-failed")
        assert body["errors"][0]["field"] == "password"

    @pytest.mark.parametrize(
        "payload",
        [{}, {"email": "not-an-email", "password": GOOD_PASSWORD, "name": "N"},
         {"email": "a@b.co", "password": GOOD_PASSWORD, "name": ""},
         {"email": "a@b.co", "password": GOOD_PASSWORD}],
    )  # fmt: skip
    async def test_malformed_input_is_a_422_problem(self, client, payload):
        is_problem(
            await client.post(f"{API}/auth/register", json=payload), 422, "validation-failed"
        )

    async def test_a_bad_verification_token_is_a_422_problem(self, client):
        is_problem(
            await client.post(f"{API}/auth/verify-email", json={"token": "x" * 40}),
            422,
            "invalid-token",
        )

    async def test_resend_is_silent_either_way(self, client, links, make_user):
        await make_user("done@example.com")
        await make_user("todo@example.com", verified=False)
        replies = [
            await client.post(f"{API}/auth/resend-verification", json={"email": e})
            for e in ("nobody@example.com", "done@example.com", "todo@example.com")
        ]
        assert {r.status_code for r in replies} == {202} and len({r.text for r in replies}) == 1
        assert [e for e, _ in links["Email verification"]] == ["todo@example.com"]

    async def test_a_form_post_is_not_accepted(self, client):
        """Only JSON: browsers cannot send JSON across sites without a CORS preflight."""
        response = await client.post(
            f"{API}/auth/login", data={"email": "a@b.co", "password": GOOD_PASSWORD}
        )
        is_problem(response, 422, "validation-failed")


class TestLogin:
    async def test_cookies_are_httponly_secure_and_scoped(self, client, make_user):
        person = await make_user()
        response = await login(client, person.email)
        cookies = {c.split("=")[0]: c for c in response.headers.get_list("set-cookie")}
        assert set(cookies) == {"smms_access", "smms_refresh"}
        for cookie in cookies.values():
            assert "HttpOnly" in cookie and "Secure" in cookie
        assert (
            "SameSite=lax" in cookies["smms_access"]
            and "Path=/api;" in cookies["smms_access"] + ";"
        )
        # The refresh token goes only to the auth endpoints and never on cross-site requests.
        assert (
            "SameSite=strict" in cookies["smms_refresh"]
            and "Path=/api/v1/auth" in cookies["smms_refresh"]
        )

    async def test_tokens_are_not_in_the_response_body(self, client, make_user):
        person = await make_user()
        body = (await login(client, person.email)).json()
        assert set(body) == {"user", "workspace", "csrf_token"}
        assert "smms" not in str(body)

    async def test_wrong_password_and_unknown_email_look_the_same(self, client, make_user):
        person = await make_user()
        wrong = await login(client, person.email, "not the password at all")
        unknown = await login(client, "nobody@example.com")
        a, b = is_problem(wrong, 401, "unauthorized"), is_problem(unknown, 401, "unauthorized")
        assert a["detail"] == b["detail"] and a["title"] == b["title"]

    async def test_unverified_with_the_right_password_is_a_403_problem(self, client, make_user):
        person = await make_user(verified=False)
        is_problem(await login(client, person.email), 403, "email-not-verified")

    async def test_the_session_endpoint_returns_the_csrf_token_again(self, client, make_user):
        person = await make_user()
        issued = (await login(client, person.email)).json()
        again = await client.get(f"{API}/auth/session")
        assert again.status_code == 200 and again.json()["csrf_token"] == issued["csrf_token"]

    async def test_no_session_is_a_401_problem(self, client):
        is_problem(await client.get(f"{API}/auth/session"), 401, "unauthorized")

    async def test_logout_ends_the_login_and_clears_cookies(self, client, make_user):
        person = await make_user()
        await login(client, person.email)
        refresh_cookie = client.cookies.get("smms_refresh", path="/api/v1/auth")
        response = await client.post(f"{API}/auth/logout")
        assert response.status_code == 204
        client.cookies.clear()
        client.cookies.set("smms_refresh", refresh_cookie, path="/api/v1/auth")
        is_problem(
            await client.post(f"{API}/auth/refresh"), 401, "unauthorized"
        )  # token is revoked

    async def test_logout_without_a_session_is_fine(self, client):
        assert (await client.post(f"{API}/auth/logout")).status_code == 204


class TestRefresh:
    async def test_refresh_rotates_both_tokens_and_the_csrf_token(self, client, make_user):
        person = await make_user()
        first = (await login(client, person.email)).json()
        old_refresh = client.cookies.get("smms_refresh", path="/api/v1/auth")
        response = await client.post(f"{API}/auth/refresh")
        assert response.status_code == 200
        assert client.cookies.get("smms_refresh", path="/api/v1/auth") != old_refresh
        assert response.json()["csrf_token"] != first["csrf_token"]
        # the new access cookie works with the new csrf token
        client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        assert (await client.get(f"{API}/users/me")).status_code == 200

    async def test_without_a_refresh_cookie_it_is_a_401_and_cookies_are_cleared(self, client):
        response = await client.post(f"{API}/auth/refresh")
        is_problem(response, 401, "unauthorized")
        assert any(
            "smms_refresh" in c and "Max-Age=0" in c
            for c in response.headers.get_list("set-cookie")
        )

    async def test_a_garbage_refresh_cookie_is_a_401(self, client):
        client.cookies.set("smms_refresh", "garbage", path="/api/v1/auth")
        is_problem(await client.post(f"{API}/auth/refresh"), 401, "unauthorized")


class TestCsrf:
    async def test_a_change_without_the_header_is_a_403(self, client, make_user, login_as):
        await login_as(await make_user())
        client.headers.pop("X-CSRF-Token")
        body = is_problem(
            await client.patch(f"{API}/users/me", json={"name": "x"}), 403, "forbidden"
        )
        assert "X-CSRF-Token" in body["detail"]

    async def test_a_wrong_header_is_a_403(self, client, make_user, login_as):
        await login_as(await make_user())
        client.headers["X-CSRF-Token"] = "0" * 64
        is_problem(await client.patch(f"{API}/users/me", json={"name": "x"}), 403, "forbidden")

    async def test_a_token_from_another_login_does_not_work(self, client, make_user, login_as):
        """The token is bound to one access token, so a leaked one is useless elsewhere."""
        person = await make_user()
        await login_as(person)
        stale = client.headers["X-CSRF-Token"]
        await login_as(person)  # a new login: a new access token and csrf token
        client.headers["X-CSRF-Token"] = stale
        is_problem(await client.patch(f"{API}/users/me", json={"name": "x"}), 403, "forbidden")

    async def test_reading_needs_no_csrf_token(self, client, make_user, login_as):
        await login_as(await make_user())
        client.headers.pop("X-CSRF-Token")
        assert (await client.get(f"{API}/users/me")).status_code == 200

    async def test_a_forged_or_expired_access_cookie_is_a_401_not_a_403(self, client):
        client.cookies.set("smms_access", "forged.token.value", path="/api")
        is_problem(await client.get(f"{API}/users/me"), 401, "unauthorized")


class TestPasswords:
    async def test_forgot_password_answers_the_same_for_every_address(
        self, client, links, make_user
    ):
        person = await make_user()
        known = await client.post(f"{API}/auth/forgot-password", json={"email": person.email})
        unknown = await client.post(
            f"{API}/auth/forgot-password", json={"email": "nobody@example.com"}
        )
        assert (
            (known.status_code, known.json())
            == (unknown.status_code, unknown.json())
            == (202, known.json())
        )
        assert [e for e, _ in links["Password reset"]] == [person.email]

    async def test_reset_with_the_emailed_token(self, client, links, make_user):
        person = await make_user()
        await client.post(f"{API}/auth/forgot-password", json={"email": person.email})
        token = links["Password reset"][0][1]
        response = await client.post(
            f"{API}/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD}
        )
        assert response.status_code == 200
        assert (await login(client, person.email, NEW_PASSWORD)).status_code == 200
        is_problem(await login(client, person.email, GOOD_PASSWORD), 401)
        # and the link does not work a second time
        again = await client.post(
            f"{API}/auth/reset-password",
            json={"token": token, "new_password": "yet another long passphrase"},
        )
        is_problem(again, 422, "invalid-token")

    async def test_change_password_logs_everyone_out(self, client, make_user):
        person = await make_user()
        await login(client, person.email)
        client.headers["X-CSRF-Token"] = (await client.get(f"{API}/auth/session")).json()[
            "csrf_token"
        ]
        response = await client.post(
            f"{API}/auth/change-password",
            json={"current_password": GOOD_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert response.status_code == 200
        is_problem(await client.post(f"{API}/auth/refresh"), 401)  # sessions are gone
        assert (await login(client, person.email, NEW_PASSWORD)).status_code == 200

    async def test_change_password_needs_the_current_password(self, client, make_user, login_as):
        await login_as(await make_user())
        body = is_problem(
            await client.post(
                f"{API}/auth/change-password",
                json={"current_password": "not the current one!", "new_password": NEW_PASSWORD},
            ),
            422,
        )
        assert body["errors"][0]["field"] == "current_password"


@pytest.mark.real_limits
class TestRateLimits:
    async def test_one_account_cannot_be_hammered(self, client, make_user):
        person = await make_user()
        statuses = [
            (await login(client, person.email, "wrong wrong wrong wrong")).status_code
            for _ in range(6)
        ]
        assert statuses == [401] * 5 + [429]

    async def test_a_429_says_when_to_retry(self, client, make_user):
        person = await make_user()
        for _ in range(5):
            await login(client, person.email, "wrong wrong wrong wrong")
        response = await login(client, person.email, "wrong wrong wrong wrong")
        is_problem(response, 429, "too-many-requests")
        assert 1 <= int(response.headers["Retry-After"]) <= 61

    async def test_one_address_cannot_try_many_accounts(self, client):
        statuses = [(await login(client, f"u{n}@example.com")).status_code for n in range(11)]
        assert statuses == [401] * 10 + [429]

    async def test_the_limit_for_one_email_does_not_block_another(self, client, make_user):
        a, b = await make_user("a@example.com"), await make_user("b@example.com")
        for _ in range(5):
            await login(client, a.email, "wrong wrong wrong wrong")
        assert (await login(client, a.email)).status_code == 429
        assert (await login(client, b.email)).status_code == 200

    async def test_signing_up_is_limited_per_address(self, client):
        statuses = [(await register(client, f"s{n}@example.com")).status_code for n in range(6)]
        assert statuses == [202] * 5 + [429]

    async def test_asking_for_resets_is_limited(self, client):
        statuses = [
            (
                await client.post(f"{API}/auth/forgot-password", json={"email": "x@example.com"})
            ).status_code
            for _ in range(6)
        ]
        assert statuses == [202] * 5 + [429]
