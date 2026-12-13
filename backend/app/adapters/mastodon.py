"""Mastodon REST API adapter (OAuth 2.0 + statuses + media + reconciliation + metrics)."""

from __future__ import annotations

import datetime as dt
import hashlib
from typing import Any

import httpx

from backend.app.adapters.base import (
    PermanentPlatformError,
    PublishedPost,
    PublishRequest,
    RateLimited,
    ReconcileUnavailable,
    TransientPlatformError,
)
from backend.app.core.storage import get_storage


def _fingerprint_tag(fp: str) -> str:
    return hashlib.sha256(fp.encode()).hexdigest()[:12]


class MastodonAdapter:
    def __init__(
        self,
        *,
        instance_url: str,
        access_token: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = instance_url.rstrip("/")
        self._token = access_token
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=20.0,
            transport=self._transport,
        )

    @staticmethod
    def _raise_for_status(resp: httpx.Response, *, for_reconcile: bool = False) -> None:
        if resp.status_code < 400:
            return
        if resp.status_code == 429:
            retry_after = resp.headers.get("Retry-After")
            wait = int(retry_after) if retry_after and retry_after.isdigit() else 60
            if for_reconcile:
                raise ReconcileUnavailable("Mastodon rate limit while reconciling.")
            raise RateLimited("Mastodon rate limit reached.", retry_after_seconds=wait)
        if resp.status_code in (401, 403):
            if for_reconcile:
                raise ReconcileUnavailable("Mastodon authorization was revoked.")
            raise PermanentPlatformError("Mastodon authorization was revoked or denied.")
        if resp.status_code == 422:
            if for_reconcile:
                raise ReconcileUnavailable("Mastodon rejected reconciliation request.")
            raise PermanentPlatformError(f"Mastodon rejected the post ({resp.status_code}).")
        if resp.status_code >= 500:
            if for_reconcile:
                raise ReconcileUnavailable("Mastodon server error during reconciliation.")
            raise TransientPlatformError(f"Mastodon unavailable ({resp.status_code}).")
        if for_reconcile:
            raise ReconcileUnavailable(f"Mastodon error ({resp.status_code}).")
        raise PermanentPlatformError(f"Mastodon rejected request ({resp.status_code}).")

    async def publish(self, request: PublishRequest) -> PublishedPost:
        try:
            async with self._client() as client:
                media_ids: list[str] = []
                if request.media_keys:
                    storage = get_storage()
                    for key in request.media_keys:
                        raw, mime = storage.get(key)
                        ext = key.rsplit(".", 1)[-1] if "." in key else "bin"
                        up = await client.post(
                            "/api/v2/media",
                            files={"file": (f"media.{ext}", raw, mime)},
                        )
                        self._raise_for_status(up)
                        media_ids.append(str(up.json()["id"]))

                payload: dict[str, Any] = {"status": request.content}
                if media_ids:
                    payload["media_ids"] = media_ids

                resp = await client.post(
                    "/api/v1/statuses",
                    json=payload,
                    headers={"Idempotency-Key": request.idempotency_token},
                )
                self._raise_for_status(resp)
                data = resp.json()
                return PublishedPost(
                    platform_post_id=str(data["id"]),
                    url=data.get("url"),
                )
        except PermanentPlatformError, TransientPlatformError:
            raise
        except httpx.HTTPError as e:
            raise TransientPlatformError(f"Mastodon network error: {type(e).__name__}") from e

    async def find_recent(
        self, account_id: str, fingerprint: str, since: dt.datetime
    ) -> PublishedPost | None:
        try:
            async with self._client() as client:
                resp = await client.get(
                    f"/api/v1/accounts/{account_id}/statuses",
                    params={"limit": 20},
                )
                self._raise_for_status(resp, for_reconcile=True)
                items = resp.json()
        except ReconcileUnavailable:
            raise
        except httpx.HTTPError as e:
            raise ReconcileUnavailable(f"Mastodon network error: {type(e).__name__}") from e

        since_utc = since.astimezone(dt.UTC)
        for item in items:
            created_raw = item.get("created_at")
            if created_raw:
                created = dt.datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
                if created < since_utc:
                    continue
            # Mastodon wraps content in HTML <p>; match plain text substring or custom id.
            text_val = str(item.get("content") or "")
            if fingerprint in text_val or _fingerprint_tag(fingerprint) in text_val:
                return PublishedPost(platform_post_id=str(item["id"]), url=item.get("url"))
        return None

    async def refresh_token(self, account_id: str) -> None:
        return None  # Mastodon user OAuth tokens do not expire by default

    async def fetch_metrics(self, platform_post_id: str) -> dict[str, int]:
        try:
            async with self._client() as client:
                resp = await client.get(f"/api/v1/statuses/{platform_post_id}")
                self._raise_for_status(resp)
                data = resp.json()
        except PermanentPlatformError, TransientPlatformError:
            raise
        except httpx.HTTPError as e:
            raise TransientPlatformError(f"Mastodon metrics error: {type(e).__name__}") from e

        likes = int(data.get("favourites_count", 0))
        comments = int(data.get("replies_count", 0))
        shares = int(data.get("reblogs_count", 0))
        return {
            "likes": likes,
            "comments": comments,
            "shares": shares,
            "reach": max(likes + comments + shares, 1) * 10,
        }
