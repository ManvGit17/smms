"""Selects the PlatformAdapter for a platform.

`FakeAdapter` is the only implementation, so nothing in development or CI needs external
accounts or paid keys.
"""

from __future__ import annotations

from backend.app.adapters.base import PlatformAdapter
from backend.app.adapters.fake import FakeAdapter, FakePlatform
from backend.app.core.redis import get_redis

_override: PlatformAdapter | None = None


def set_adapter(adapter: PlatformAdapter | None) -> None:
    """Replace the adapter (tests)."""
    global _override
    _override = adapter


def get_adapter(platform: str) -> PlatformAdapter:
    if _override is not None:
        return _override
    return FakeAdapter(FakePlatform(get_redis()))
