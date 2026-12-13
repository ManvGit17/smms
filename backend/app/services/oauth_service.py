"""OAuth 2.0 + PKCE, Bluesky app-password login, token rotation, and refresh."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import secrets
import uuid
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from backend.app.adapters.base import PermanentPlatformError, TransientPlatformError
from backend.app.adapters.bluesky import BlueskyAdapter
from backend.app.core.crypto import EncryptedToken, EnvelopeCipher
from backend.app.core.errors import ServiceUnavailable, ValidationFailed
from backend.app.core.redis import get_redis
from backend.app.core.settings import get_settings
from backend.app.models import OAuthToken, SocialAccount
from backend.app.repositories.scoped import AuditRepository

logger = logging.getLogger(__name__)

STATE_TTL_SECONDS = 600


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _state_key(state: str) -> str:
    return f"smms:oauth:state:{state}"


def _callback_url(platform: str) -> str:
    base = get_settings().public_url.rstrip("/")
    return f"{base}/api/v1/accounts/callback/{platform}"


def _validate_https_url(url: str) -> str:
    clean = url.strip().rstrip("/")
    if not clean.startswith("https://") and not clean.startswith("http://127.0.0.1"):
        raise ValidationFailed("Instance URL must start with https://.")
    return clean


async def start_oauth(
    *,
    platform: str,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    instance_url: str | None = None,
) -> tuple[str, str]:
    """Start OAuth 2.0 PKCE flow. Returns `(authorize_url, state)`."""
    settings = get_settings()
    if platform != "Mastodon":
        raise ValidationFailed(f"OAuth flow for {platform} requires platform developer app setup.")
    if not settings.mastodon_client_id or not settings.mastodon_client_secret:
        raise ServiceUnavailable(
            "Mastodon OAuth is not configured (set SMMS_MASTODON_CLIENT_ID and "
            "SMMS_MASTODON_CLIENT_SECRET)."
        )

    base = _validate_https_url(instance_url or settings.mastodon_default_instance)
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(32)
    payload = json.dumps(
        {
            "workspace_id": str(workspace_id),
            "user_id": str(user_id),
            "platform": platform,
            "instance_url": base,
            "code_verifier": verifier,
        }
    )
    await get_redis().set(_state_key(state), payload, ex=STATE_TTL_SECONDS)

    query = urlencode(
        {
            "response_type": "code",
            "client_id": settings.mastodon_client_id,
            "redirect_uri": _callback_url(platform),
            "scope": "read:accounts read:statuses write:statuses write:media",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"{base}/oauth/authorize?{query}", state


async def _upsert_account_and_token(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    platform: str,
    external_id: str,
    display_name: str | None,
    instance_url: str,
    access_token: str,
    refresh_token: str | None,
    expires_at: dt.datetime | None,
) -> SocialAccount:
    stmt = (
        select(SocialAccount)
        .where(
            SocialAccount.workspace_id == workspace_id,
            SocialAccount.platform == platform,
            SocialAccount.account_id == external_id,
        )
        .options(selectinload(SocialAccount.oauth_token))
    )
    account = (await session.scalars(stmt)).first()
    existing_tok: OAuthToken | None = None
    if account is None:
        account = SocialAccount(
            workspace_id=workspace_id,
            platform=platform,
            account_id=external_id,
            display_name=display_name,
            status="connected",
            instance_url=instance_url,
            created_by=user_id,
        )
        session.add(account)
        await session.flush()
    else:
        existing_tok = account.oauth_token
        account.display_name = display_name or account.display_name
        account.status = "connected"
        account.instance_url = instance_url
        account.needs_reauth_reason = None

    encrypted = EnvelopeCipher.from_settings().encrypt_pair(
        access_token, refresh_token, context=str(account.id)
    )
    if existing_tok is None:
        session.add(
            OAuthToken(
                social_account_id=account.id,
                key_id=encrypted.key_id,
                wrapped_dek=encrypted.wrapped_dek,
                access_ciphertext=encrypted.access_ciphertext,
                refresh_ciphertext=encrypted.refresh_ciphertext,
                expires_at=expires_at,
            )
        )
    else:
        existing_tok.key_id = encrypted.key_id
        existing_tok.wrapped_dek = encrypted.wrapped_dek
        existing_tok.access_ciphertext = encrypted.access_ciphertext
        existing_tok.refresh_ciphertext = encrypted.refresh_ciphertext
        existing_tok.expires_at = expires_at

    await session.flush()
    await AuditRepository(session, workspace_id).record(
        "account.connected", user_id, {"platform": platform, "account_id": external_id}
    )
    return account


async def finish_oauth(
    session: AsyncSession,
    *,
    platform: str,
    state: str,
    code: str,
    expected_workspace_id: uuid.UUID,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SocialAccount:
    """Validate single-use OAuth state, exchange PKCE code, and store encrypted tokens."""
    redis = get_redis()
    raw = await redis.getdel(_state_key(state))
    if raw is None:
        raise ValidationFailed("OAuth state is invalid or expired.")
    saved = json.loads(raw)
    if saved.get("platform") != platform or saved.get("workspace_id") != str(expected_workspace_id):
        raise ValidationFailed("OAuth state does not match this workspace or platform.")

    settings = get_settings()
    if not settings.mastodon_client_id or not settings.mastodon_client_secret:
        raise ServiceUnavailable("Mastodon OAuth is not configured.")

    base = str(saved["instance_url"])
    async with httpx.AsyncClient(base_url=base, timeout=20.0, transport=transport) as client:
        tok_resp = await client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": settings.mastodon_client_id,
                "client_secret": settings.mastodon_client_secret.get_secret_value(),
                "redirect_uri": _callback_url(platform),
                "code_verifier": saved["code_verifier"],
            },
        )
        if tok_resp.status_code >= 400:
            raise ValidationFailed("Platform rejected the authorization code.")
        tok_data = tok_resp.json()
        access_token = str(tok_data["access_token"])
        refresh_token = tok_data.get("refresh_token")
        expires_in = tok_data.get("expires_in")
        expires_at = (
            dt.datetime.now(dt.UTC) + dt.timedelta(seconds=int(expires_in)) if expires_in else None
        )

        me_resp = await client.get(
            "/api/v1/accounts/verify_credentials",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if me_resp.status_code >= 400:
            raise ValidationFailed("Could not read account profile from Mastodon.")
        me = me_resp.json()

    return await _upsert_account_and_token(
        session,
        workspace_id=expected_workspace_id,
        user_id=uuid.UUID(saved["user_id"]),
        platform=platform,
        external_id=str(me["id"]),
        display_name=me.get("display_name") or me.get("acct"),
        instance_url=base,
        access_token=access_token,
        refresh_token=str(refresh_token) if refresh_token else None,
        expires_at=expires_at,
    )


async def connect_bluesky(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    handle: str,
    app_password: str,
    pds_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SocialAccount:
    """Create an ATProto session with handle + App Password and store encrypted JWTs."""
    base = _validate_https_url(pds_url or get_settings().bluesky_pds_url)
    async with httpx.AsyncClient(base_url=base, timeout=20.0, transport=transport) as client:
        resp = await client.post(
            "/xrpc/com.atproto.server.createSession",
            json={"identifier": handle.strip(), "password": app_password},
        )
        if resp.status_code >= 400:
            raise ValidationFailed("Bluesky rejected the handle or app password.")
        data = resp.json()

    # Bluesky access JWTs are short-lived (~2h); schedule refresh ahead of expiry.
    expires_at = dt.datetime.now(dt.UTC) + dt.timedelta(hours=1, minutes=50)
    return await _upsert_account_and_token(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        platform="Bluesky",
        external_id=str(data["did"]),
        display_name=str(data.get("handle") or handle.strip()),
        instance_url=base,
        access_token=str(data["accessJwt"]),
        refresh_token=str(data["refreshJwt"]),
        expires_at=expires_at,
    )


async def rotate_token_keys(session: AsyncSession) -> int:
    """Re-wrap every OAuthToken DEK under the active `SMMS_TOKEN_KEY_ID`."""
    cipher = EnvelopeCipher.from_settings()
    tokens = list((await session.scalars(select(OAuthToken))).all())
    rotated = 0
    for tok in tokens:
        if tok.key_id == cipher.active_key_id:
            continue
        rewrapped = cipher.rewrap(
            EncryptedToken(
                key_id=tok.key_id,
                wrapped_dek=tok.wrapped_dek,
                access_ciphertext=tok.access_ciphertext,
                refresh_ciphertext=tok.refresh_ciphertext,
            ),
            context=str(tok.social_account_id),
        )
        tok.key_id = rewrapped.key_id
        tok.wrapped_dek = rewrapped.wrapped_dek
        rotated += 1
    await session.flush()
    return rotated


async def refresh_expiring_tokens(
    session: AsyncSession,
    *,
    now: dt.datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, int]:
    """Refresh tokens expiring within `token_refresh_skew_seconds`.
    Revoked tokens mark the account `needs_reauth` cleanly."""
    settings = get_settings()
    now = now or dt.datetime.now(dt.UTC)
    horizon = now + dt.timedelta(seconds=settings.token_refresh_skew_seconds)
    cipher = EnvelopeCipher.from_settings()

    stmt = (
        select(OAuthToken)
        .join(SocialAccount, SocialAccount.id == OAuthToken.social_account_id)
        .where(
            SocialAccount.status == "connected",
            OAuthToken.expires_at.is_not(None),
            OAuthToken.expires_at <= horizon,
            OAuthToken.refresh_ciphertext.is_not(None),
        )
        .options(selectinload(OAuthToken.social_account))
    )
    due = list((await session.scalars(stmt)).all())
    counts = {"refreshed": 0, "needs_reauth": 0, "transient_errors": 0}

    for tok in due:
        account = tok.social_account
        access, refresh = cipher.decrypt_pair(
            EncryptedToken(
                key_id=tok.key_id,
                wrapped_dek=tok.wrapped_dek,
                access_ciphertext=tok.access_ciphertext,
                refresh_ciphertext=tok.refresh_ciphertext,
            ),
            context=str(account.id),
        )
        if not refresh:
            continue
        try:
            if account.platform == "Bluesky":
                adapter = BlueskyAdapter(
                    pds_url=account.instance_url or settings.bluesky_pds_url,
                    access_jwt=access,
                    refresh_jwt=refresh,
                    did=account.account_id,
                    handle=account.display_name or account.account_id,
                    transport=transport,
                )
                new_access, new_refresh = await adapter.refresh_session()
                new_exp = now + dt.timedelta(hours=1, minutes=50)
            else:
                continue

            sealed = cipher.encrypt_pair(new_access, new_refresh, context=str(account.id))
            tok.key_id = sealed.key_id
            tok.wrapped_dek = sealed.wrapped_dek
            tok.access_ciphertext = sealed.access_ciphertext
            tok.refresh_ciphertext = sealed.refresh_ciphertext
            tok.expires_at = new_exp
            counts["refreshed"] += 1
        except PermanentPlatformError as e:
            account.status = "needs_reauth"
            account.needs_reauth_reason = str(e)
            counts["needs_reauth"] += 1
            logger.warning("account %s marked needs_reauth: %s", account.id, e)
        except TransientPlatformError:
            counts["transient_errors"] += 1
    await session.flush()
    return counts
