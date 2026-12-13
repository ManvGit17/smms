"""Bluesky (AT Protocol) adapter: createRecord, uploadBlob, refreshSession, metrics."""

from __future__ import annotations

import datetime as dt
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


class BlueskyAdapter:
    def __init__(
        self,
        *,
        pds_url: str,
        access_jwt: str,
        did: str,
        refresh_jwt: str | None = None,
        handle: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = pds_url.rstrip("/")
        self._access_jwt = access_jwt
        self._refresh_jwt = refresh_jwt
        self._did = did
        self._handle = handle or did
        self._transport = transport

    def _client(self, *, token: str | None = None) -> httpx.AsyncClient:
        tok = token or self._access_jwt
        return httpx.AsyncClient(
            base_url=self._base_url,
            headers={"Authorization": f"Bearer {tok}"},
            timeout=20.0,
            transport=self._transport,
        )

    @staticmethod
    def _raise_for_status(resp: httpx.Response, *, for_reconcile: bool = False) -> None:
        if resp.status_code < 400:
            return
        if resp.status_code == 429:
            retry = resp.headers.get("Retry-After")
            wait = int(retry) if retry and retry.isdigit() else 60
            if for_reconcile:
                raise ReconcileUnavailable("Bluesky rate limit during reconciliation.")
            raise RateLimited("Bluesky rate limit reached.", retry_after_seconds=wait)
        if resp.status_code in (401, 403):
            if for_reconcile:
                raise ReconcileUnavailable("Bluesky session expired or revoked.")
            raise PermanentPlatformError("Bluesky authorization expired or was revoked.")
        if resp.status_code == 400:
            if for_reconcile:
                raise ReconcileUnavailable("Bluesky rejected reconciliation query.")
            raise PermanentPlatformError(f"Bluesky rejected the post ({resp.status_code}).")
        if resp.status_code >= 500:
            if for_reconcile:
                raise ReconcileUnavailable("Bluesky server error during reconciliation.")
            raise TransientPlatformError(f"Bluesky unavailable ({resp.status_code}).")
        if for_reconcile:
            raise ReconcileUnavailable(f"Bluesky error ({resp.status_code}).")
        raise PermanentPlatformError(f"Bluesky rejected request ({resp.status_code}).")

    def _web_url(self, uri: str) -> str | None:
        # at://did:plc:.../app.bsky.feed.post/<rkey> -> https://bsky.app/profile/<handle>/post/<rkey>
        if uri.startswith("at://"):
            rkey = uri.rsplit("/", 1)[-1]
            return f"https://bsky.app/profile/{self._handle}/post/{rkey}"
        return None

    async def publish(self, request: PublishRequest) -> PublishedPost:
        now_iso = dt.datetime.now(dt.UTC).isoformat().replace("+00:00", "Z")
        try:
            async with self._client() as client:
                images: list[dict[str, Any]] = []
                if request.media_keys:
                    storage = get_storage()
                    for key in request.media_keys[:4]:
                        raw, mime = storage.get(key)
                        up = await client.post(
                            "/xrpc/com.atproto.repo.uploadBlob",
                            content=raw,
                            headers={"Content-Type": mime},
                        )
                        self._raise_for_status(up)
                        images.append({"alt": "", "image": up.json()["blob"]})

                record: dict[str, Any] = {
                    "$type": "app.bsky.feed.post",
                    "text": request.content,
                    "createdAt": now_iso,
                }
                if images:
                    record["embed"] = {"$type": "app.bsky.embed.images", "images": images}

                resp = await client.post(
                    "/xrpc/com.atproto.repo.createRecord",
                    json={
                        "repo": self._did,
                        "collection": "app.bsky.feed.post",
                        "record": record,
                    },
                )
                self._raise_for_status(resp)
                uri = str(resp.json()["uri"])
                return PublishedPost(platform_post_id=uri, url=self._web_url(uri))
        except PermanentPlatformError, TransientPlatformError:
            raise
        except httpx.HTTPError as e:
            raise TransientPlatformError(f"Bluesky network error: {type(e).__name__}") from e

    async def find_recent(
        self, account_id: str, fingerprint: str, since: dt.datetime
    ) -> PublishedPost | None:
        try:
            async with self._client() as client:
                resp = await client.get(
                    "/xrpc/app.bsky.feed.getAuthorFeed",
                    params={"actor": self._did, "limit": 20},
                )
                self._raise_for_status(resp, for_reconcile=True)
                feed = resp.json().get("feed", [])
        except ReconcileUnavailable:
            raise
        except httpx.HTTPError as e:
            raise ReconcileUnavailable(f"Bluesky network error: {type(e).__name__}") from e

        since_utc = since.astimezone(dt.UTC)
        for item in feed:
            post = item.get("post", {})
            rec = post.get("record", {})
            created_raw = rec.get("createdAt")
            if created_raw:
                created = dt.datetime.fromisoformat(str(created_raw).replace("Z", "+00:00"))
                if created < since_utc:
                    continue
            if fingerprint in str(rec.get("text", "")):
                uri = str(post["uri"])
                return PublishedPost(platform_post_id=uri, url=self._web_url(uri))
        return None

    async def refresh_session(self) -> tuple[str, str]:
        if not self._refresh_jwt:
            raise PermanentPlatformError("No Bluesky refresh token stored.")
        try:
            async with self._client(token=self._refresh_jwt) as client:
                resp = await client.post("/xrpc/com.atproto.server.refreshSession")
                self._raise_for_status(resp)
                data = resp.json()
                self._access_jwt = str(data["accessJwt"])
                self._refresh_jwt = str(data["refreshJwt"])
                return self._access_jwt, self._refresh_jwt
        except PermanentPlatformError, TransientPlatformError:
            raise
        except httpx.HTTPError as e:
            raise TransientPlatformError(f"Bluesky refresh error: {type(e).__name__}") from e

    async def refresh_token(self, account_id: str) -> None:
        await self.refresh_session()

    async def fetch_metrics(self, platform_post_id: str) -> dict[str, int]:
        try:
            async with self._client() as client:
                resp = await client.get(
                    "/xrpc/app.bsky.feed.getPosts",
                    params={"uris": platform_post_id},
                )
                self._raise_for_status(resp)
                posts = resp.json().get("posts", [])
        except PermanentPlatformError, TransientPlatformError:
            raise
        except httpx.HTTPError as e:
            raise TransientPlatformError(f"Bluesky metrics error: {type(e).__name__}") from e

        if not posts:
            return {"likes": 0, "comments": 0, "shares": 0, "reach": 0}
        p = posts[0]
        likes = int(p.get("likeCount", 0))
        comments = int(p.get("replyCount", 0))
        shares = int(p.get("repostCount", 0))
        return {
            "likes": likes,
            "comments": comments,
            "shares": shares,
            "reach": max(likes + comments + shares, 1) * 10,
        }
