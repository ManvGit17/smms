"""Selects the right PlatformAdapter for a platform or connected account.

`FakeAdapter` remains the default for tests and for accounts without stored OAuth tokens,
so nothing in development or CI needs external accounts or paid keys.
"""

from __future__ import annotations

from backend.app.adapters.base import PlatformAdapter
from backend.app.adapters.bluesky import BlueskyAdapter
from backend.app.adapters.fake import FakeAdapter, FakePlatform
from backend.app.adapters.mastodon import MastodonAdapter
from backend.app.core.crypto import EncryptedToken, EnvelopeCipher
from backend.app.core.redis import get_redis
from backend.app.core.settings import get_settings
from backend.app.models import SocialAccount

_override: PlatformAdapter | None = None


def set_adapter(adapter: PlatformAdapter | None) -> None:
    """Replace the adapter (tests)."""
    global _override
    _override = adapter


def get_adapter(platform: str) -> PlatformAdapter:
    if _override is not None:
        return _override
    return FakeAdapter(FakePlatform(get_redis()))


def get_adapter_for_account(account: SocialAccount) -> PlatformAdapter:
    """Return a real adapter when the account holds encrypted OAuth tokens, else FakeAdapter."""
    if _override is not None:
        return _override
    if account.account_id.startswith("fake-") or account.oauth_token is None:
        return FakeAdapter(FakePlatform(get_redis()))

    tok = account.oauth_token
    cipher = EnvelopeCipher.from_settings()
    access_token, refresh_token = cipher.decrypt_pair(
        EncryptedToken(
            key_id=tok.key_id,
            wrapped_dek=tok.wrapped_dek,
            access_ciphertext=tok.access_ciphertext,
            refresh_ciphertext=tok.refresh_ciphertext,
        ),
        context=str(account.id),
    )
    settings = get_settings()
    if account.platform == "Mastodon":
        return MastodonAdapter(
            instance_url=account.instance_url or settings.mastodon_default_instance,
            access_token=access_token,
        )
    if account.platform == "Bluesky":
        return BlueskyAdapter(
            pds_url=account.instance_url or settings.bluesky_pds_url,
            access_jwt=access_token,
            refresh_jwt=refresh_token,
            did=account.account_id,
            handle=account.display_name or account.account_id,
        )
    return FakeAdapter(FakePlatform(get_redis()))
