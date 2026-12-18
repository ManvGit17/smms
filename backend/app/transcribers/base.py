"""The small Transcriber protocol: audio bytes in, text out.

Adding another provider (e.g. an external speech API) means implementing one class with
`transcribe(...)` and registering it in `registry.py`; routes, storage and the UI do not
change.
"""

from __future__ import annotations

from typing import Protocol


class TranscriberError(Exception):
    """Raised when transcription fails or the provider is unavailable."""


class Transcriber(Protocol):
    provider_name: str

    async def transcribe(self, audio: bytes, mime_type: str, language: str = "en") -> str:
        """Convert audio bytes into a plain-text transcript."""
        ...
