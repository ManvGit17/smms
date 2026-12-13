"""Platform tests: envelope encryption, key rotation, OAuth PKCE/state, Mastodon & Bluesky
adapters (recorded HTTP responses via httpx.MockTransport), token refresh, needs_reauth,
and pre-schedule platform validation.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import logging
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select

from backend.app.adapters.base import (
    PermanentPlatformError,
    PublishRequest,
    RateLimited,
    ReconcileUnavailable,
    TransientPlatformError,
)
from backend.app.adapters.bluesky import BlueskyAdapter
from backend.app.adapters.mastodon import MastodonAdapter
from backend.app.core.crypto import CryptoError, EncryptedToken, EnvelopeCipher
from backend.app.core.errors import ValidationFailed
from backend.app.core.settings import reset_settings_cache
from backend.app.models import OAuthToken
from backend.app.services import account_service, oauth_service, post_service
from tests.conftest import API

# ---------------------------------------------------------------------------
# Envelope encryption & key rotation
# ---------------------------------------------------------------------------


def test_envelope_encryption_and_key_rotation(monkeypatch) -> None:
    monkeypatch.setenv("SMMS_TOKEN_KEY_ID", "k1")
    monkeypatch.setenv("SMMS_TOKEN_ENCRYPTION_KEY", "first-kek-secret-value-0123456789")
    reset_settings_cache()
    try:
        c1 = EnvelopeCipher.from_settings()
        sealed = c1.encrypt_pair("tok-secret-access", "tok-secret-refresh", context="acct-1")
        assert sealed.key_id == "k1"
        assert b"tok-secret" not in sealed.access_ciphertext
        assert b"tok-secret" not in sealed.wrapped_dek
        assert c1.decrypt_pair(sealed, context="acct-1") == (
            "tok-secret-access",
            "tok-secret-refresh",
        )
        # Wrong AAD context fails
        with pytest.raises(CryptoError):
            c1.decrypt_pair(sealed, context="acct-2")

        # Rotate to k2 while keeping k1 in previous keys
        monkeypatch.setenv("SMMS_TOKEN_KEY_ID", "k2")
        monkeypatch.setenv("SMMS_TOKEN_ENCRYPTION_KEY", "second-kek-secret-value-0123456789")
        monkeypatch.setenv(
            "SMMS_TOKEN_PREVIOUS_KEYS",
            json.dumps({"k1": "first-kek-secret-value-0123456789"}),
        )
        reset_settings_cache()
        c2 = EnvelopeCipher.from_settings()
        rotated = c2.rewrap(sealed, context="acct-1")
        assert rotated.key_id == "k2"
        assert c2.decrypt_pair(rotated, context="acct-1") == (
            "tok-secret-access",
            "tok-secret-refresh",
        )
    finally:
        monkeypatch.undo()
        reset_settings_cache()


async def test_db_token_key_rotation_and_no_leak_in_api_or_logs(
    client, db_session, make_user, login_as, monkeypatch, caplog
) -> None:
    caplog.set_level(logging.DEBUG)
    person = await login_as(await make_user())
    monkeypatch.setenv("SMMS_TOKEN_KEY_ID", "v1")
    monkeypatch.setenv("SMMS_TOKEN_ENCRYPTION_KEY", "kek-v1-secret-material-1234567890")
    reset_settings_cache()

    def bsky_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.server.createSession":
            return httpx.Response(
                200,
                json={
                    "did": "did:plc:alice123",
                    "handle": "alice.bsky.social",
                    "accessJwt": "super-secret-bsky-access-jwt",
                    "refreshJwt": "super-secret-bsky-refresh-jwt",
                },
            )
        return httpx.Response(404)

    try:
        account = await oauth_service.connect_bluesky(
            db_session,
            workspace_id=person.workspace_id,
            user_id=person.user_id,
            handle="alice.bsky.social",
            app_password="app-pw-secret-value",
            transport=httpx.MockTransport(bsky_handler),
        )
        account_id = account.id
        await db_session.flush()

        # API response must never expose tokens or app password
        listed = (await client.get(f"{API}/accounts")).json()["items"]
        raw_json = json.dumps(listed)
        assert "super-secret-bsky" not in raw_json
        assert "app-pw-secret-value" not in raw_json
        assert listed[0]["status"] == "connected"

        # Rotate KEK to v2
        monkeypatch.setenv("SMMS_TOKEN_KEY_ID", "v2")
        monkeypatch.setenv("SMMS_TOKEN_ENCRYPTION_KEY", "kek-v2-secret-material-1234567890")
        monkeypatch.setenv(
            "SMMS_TOKEN_PREVIOUS_KEYS",
            json.dumps({"v1": "kek-v1-secret-material-1234567890"}),
        )
        reset_settings_cache()
        assert await oauth_service.rotate_token_keys(db_session) == 1
        tok = (
            await db_session.scalars(
                select(OAuthToken).where(OAuthToken.social_account_id == account_id)
            )
        ).one()
        assert tok.key_id == "v2"
        access, refresh = EnvelopeCipher.from_settings().decrypt_pair(
            EncryptedToken(
                key_id=tok.key_id,
                wrapped_dek=tok.wrapped_dek,
                access_ciphertext=tok.access_ciphertext,
                refresh_ciphertext=tok.refresh_ciphertext,
            ),
            context=str(account_id),
        )
        assert access == "super-secret-bsky-access-jwt"
        assert refresh == "super-secret-bsky-refresh-jwt"

        # No plaintext secret in logs
        assert "super-secret-bsky" not in caplog.text
        assert "app-pw-secret-value" not in caplog.text
    finally:
        monkeypatch.undo()
        reset_settings_cache()


# ---------------------------------------------------------------------------
# OAuth PKCE + single-use state
# ---------------------------------------------------------------------------


async def test_mastodon_oauth_pkce_state_single_use_and_isolation(
    db_session, make_user, monkeypatch
) -> None:
    alice = await make_user()
    bob = await make_user()
    monkeypatch.setenv("SMMS_MASTODON_CLIENT_ID", "masto-client-id")
    monkeypatch.setenv("SMMS_MASTODON_CLIENT_SECRET", "masto-client-secret")
    reset_settings_cache()

    def masto_oauth(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth/token":
            return httpx.Response(
                200,
                json={"access_token": "masto-tok-123", "token_type": "Bearer"},
            )
        if request.url.path == "/api/v1/accounts/verify_credentials":
            return httpx.Response(
                200,
                json={"id": "42", "acct": "alice", "display_name": "Alice on Mastodon"},
            )
        return httpx.Response(404)

    try:
        auth_url, state = await oauth_service.start_oauth(
            platform="Mastodon",
            workspace_id=alice.workspace_id,
            user_id=alice.user_id,
            instance_url="https://mastodon.example",
        )
        qs = parse_qs(urlparse(auth_url).query)
        assert qs["code_challenge_method"] == ["S256"]
        assert qs["state"] == [state]

        # Wrong workspace is rejected (and state is consumed)
        with pytest.raises(ValidationFailed):
            await oauth_service.finish_oauth(
                db_session,
                platform="Mastodon",
                state=state,
                code="code-1",
                expected_workspace_id=bob.workspace_id,
                transport=httpx.MockTransport(masto_oauth),
            )

        # Replay fails
        with pytest.raises(ValidationFailed):
            await oauth_service.finish_oauth(
                db_session,
                platform="Mastodon",
                state=state,
                code="code-1",
                expected_workspace_id=alice.workspace_id,
                transport=httpx.MockTransport(masto_oauth),
            )

        # Fresh start succeeds
        _, state2 = await oauth_service.start_oauth(
            platform="Mastodon",
            workspace_id=alice.workspace_id,
            user_id=alice.user_id,
            instance_url="https://mastodon.example",
        )
        acc = await oauth_service.finish_oauth(
            db_session,
            platform="Mastodon",
            state=state2,
            code="code-2",
            expected_workspace_id=alice.workspace_id,
            transport=httpx.MockTransport(masto_oauth),
        )
        assert acc.platform == "Mastodon"
        assert acc.account_id == "42"
        assert acc.display_name == "Alice on Mastodon"
        assert acc.status == "connected"
    finally:
        monkeypatch.undo()
        reset_settings_cache()


# ---------------------------------------------------------------------------
# Recorded HTTP contract tests for Mastodon & Bluesky adapters
# ---------------------------------------------------------------------------


async def test_mastodon_adapter_contract(storage) -> None:
    storage.put("ws/pic.jpg", io.BytesIO(b"\xff\xd8\xff\xe0" + b"0" * 20), "image/jpeg")
    seen_idempotency: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/media":
            return httpx.Response(200, json={"id": "media-99"})
        if request.url.path == "/api/v1/statuses":
            seen_idempotency.append(request.headers.get("Idempotency-Key"))
            return httpx.Response(
                200,
                json={"id": "status-777", "url": "https://mastodon.example/@alice/status-777"},
            )
        if request.url.path == "/api/v1/accounts/42/statuses":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "status-777",
                        "url": "https://mastodon.example/@alice/status-777",
                        "created_at": dt.datetime.now(dt.UTC).isoformat(),
                        "content": "<p>Hello Mastodon</p>",
                    }
                ],
            )
        if request.url.path == "/api/v1/statuses/status-777":
            return httpx.Response(
                200,
                json={"favourites_count": 12, "replies_count": 3, "reblogs_count": 4},
            )
        return httpx.Response(404)

    adapter = MastodonAdapter(
        instance_url="https://mastodon.example",
        access_token="masto-tok",
        transport=httpx.MockTransport(handler),
    )
    req = PublishRequest(
        account_id="42",
        platform="Mastodon",
        content="Hello Mastodon",
        media_keys=("ws/pic.jpg",),
        attempt_no=1,
        idempotency_token="target-uuid-1",
    )
    pub = await adapter.publish(req)
    assert pub.platform_post_id == "status-777"
    assert pub.url == "https://mastodon.example/@alice/status-777"
    assert seen_idempotency == ["target-uuid-1"]

    metrics = await adapter.fetch_metrics("status-777")
    assert metrics["likes"] == 12 and metrics["comments"] == 3 and metrics["shares"] == 4

    # Error mapping: 429 -> RateLimited, 401 -> Permanent, 503 -> Transient
    rate_adapter = MastodonAdapter(
        instance_url="https://mastodon.example",
        access_token="masto-tok",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(429, headers={"Retry-After": "17"})
        ),
    )
    with pytest.raises(RateLimited) as rl:
        await rate_adapter.publish(req)
    assert rl.value.retry_after_seconds == 17

    revoked_adapter = MastodonAdapter(
        instance_url="https://mastodon.example",
        access_token="masto-tok",
        transport=httpx.MockTransport(lambda _r: httpx.Response(401)),
    )
    with pytest.raises(PermanentPlatformError):
        await revoked_adapter.publish(req)
    with pytest.raises(ReconcileUnavailable):
        await revoked_adapter.find_recent("42", req.fingerprint, dt.datetime.now(dt.UTC))

    down_adapter = MastodonAdapter(
        instance_url="https://mastodon.example",
        access_token="masto-tok",
        transport=httpx.MockTransport(lambda _r: httpx.Response(503)),
    )
    with pytest.raises(TransientPlatformError):
        await down_adapter.publish(req)


async def test_bluesky_adapter_contract_and_revocation_marks_needs_reauth(
    db_session, make_user, storage
) -> None:
    storage.put("ws/img.png", io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 20), "image/png")

    def bsky_ok(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/xrpc/com.atproto.repo.uploadBlob":
            return httpx.Response(200, json={"blob": {"$type": "blob", "size": 28}})
        if request.url.path == "/xrpc/com.atproto.repo.createRecord":
            return httpx.Response(
                200, json={"uri": "at://did:plc:alice123/app.bsky.feed.post/3kxyz"}
            )
        if request.url.path == "/xrpc/app.bsky.feed.getPosts":
            return httpx.Response(
                200, json={"posts": [{"likeCount": 7, "replyCount": 2, "repostCount": 1}]}
            )
        return httpx.Response(404)

    adapter = BlueskyAdapter(
        pds_url="https://bsky.social",
        access_jwt="jwt-a",
        refresh_jwt="jwt-r",
        did="did:plc:alice123",
        handle="alice.bsky.social",
        transport=httpx.MockTransport(bsky_ok),
    )
    req = PublishRequest(
        account_id="did:plc:alice123",
        platform="Bluesky",
        content="Hello Bluesky",
        media_keys=("ws/img.png",),
        attempt_no=1,
        idempotency_token="t-1",
    )
    pub = await adapter.publish(req)
    assert pub.platform_post_id == "at://did:plc:alice123/app.bsky.feed.post/3kxyz"
    assert pub.url == "https://bsky.app/profile/alice.bsky.social/post/3kxyz"
    m = await adapter.fetch_metrics(pub.platform_post_id)
    assert m["likes"] == 7 and m["comments"] == 2 and m["shares"] == 1

    # Revoked refresh token marks account needs_reauth rather than crashing
    person = await make_user()
    acc = await oauth_service.connect_bluesky(
        db_session,
        workspace_id=person.workspace_id,
        user_id=person.user_id,
        handle="alice.bsky.social",
        app_password="pw-ok",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "did": "did:plc:alice123",
                    "handle": "alice.bsky.social",
                    "accessJwt": "a1",
                    "refreshJwt": "r1",
                },
            )
        ),
    )
    tok = (
        await db_session.scalars(select(OAuthToken).where(OAuthToken.social_account_id == acc.id))
    ).one()
    tok.expires_at = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
    await db_session.flush()

    counts = await oauth_service.refresh_expiring_tokens(
        db_session,
        transport=httpx.MockTransport(lambda _r: httpx.Response(401)),
    )
    assert counts["needs_reauth"] == 1
    await db_session.refresh(acc)
    assert acc.status == "needs_reauth"
    assert acc.needs_reauth_reason is not None


async def test_pre_schedule_validation_rejects_overlimit_posts(db_session, make_user) -> None:
    person = await make_user()
    tw = await account_service.connect_account(
        db_session, person.workspace_id, person.user_id, "Twitter", "tw-check", "TW"
    )
    post = await post_service.create_draft(
        db_session, person.workspace_id, person.user_id, "Too long", "x" * 285, [tw.id]
    )
    with pytest.raises(ValidationFailed, match="characters over"):
        await post_service.schedule_post(
            db_session,
            person.workspace_id,
            person.user_id,
            post.id,
            dt.datetime.now(dt.UTC) + dt.timedelta(hours=1),
        )
