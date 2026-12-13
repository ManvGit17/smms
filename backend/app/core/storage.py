"""Object storage for uploaded media, through the S3 API.

Only the S3 protocol is used, so the server behind it (SeaweedFS locally) can be
swapped for another S3-compatible one by changing settings. The database stores the
object key, never the bytes.
"""

from __future__ import annotations

from typing import IO, Protocol

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from backend.app.core.settings import get_settings


class Storage(Protocol):
    def put(self, key: str, data: IO[bytes], content_type: str) -> None: ...
    def get(self, key: str) -> tuple[bytes, str]: ...
    def delete(self, key: str) -> None: ...


class S3Storage:
    def __init__(self) -> None:
        settings = get_settings()
        self._bucket = settings.s3_bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            region_name="us-east-1",  # required by the client; ignored by SeaweedFS
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                retries={"max_attempts": 3},
            ),
        )
        self._bucket_ready = False

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self._bucket)
        self._bucket_ready = True

    def put(self, key: str, data: IO[bytes], content_type: str) -> None:
        self._ensure_bucket()
        self._client.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)

    def get(self, key: str) -> tuple[bytes, str]:
        obj = self._client.get_object(Bucket=self._bucket, Key=key)
        return obj["Body"].read(), obj.get("ContentType", "application/octet-stream")

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=key)


class MemoryStorage:
    """In-memory stand-in used by tests, so they need no S3 server."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put(self, key: str, data: IO[bytes], content_type: str) -> None:
        # boto3 needs a seekable stream (it measures it for checksums); a stand-in that
        # accepted anything would hide that, as happened once. Be as strict as the real one.
        data.tell()
        self.objects[key] = (data.read(), content_type)

    def get(self, key: str) -> tuple[bytes, str]:
        return self.objects[key]

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)


_storage: Storage | None = None


def get_storage() -> Storage:
    global _storage
    if _storage is None:
        _storage = S3Storage()
    return _storage


def set_storage(storage: Storage | None) -> None:
    global _storage
    _storage = storage
