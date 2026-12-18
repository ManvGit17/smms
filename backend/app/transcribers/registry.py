"""Selects the active Transcriber from settings (config-only switch)."""

from __future__ import annotations

from backend.app.core.settings import get_settings
from backend.app.transcribers.base import Transcriber, TranscriberError
from backend.app.transcribers.fake import FakeTranscriber
from backend.app.transcribers.whisper import WhisperTranscriber

_override: Transcriber | None = None


def set_transcriber(transcriber: Transcriber | None) -> None:
    """Replace the active transcriber (tests)."""
    global _override
    _override = transcriber


def get_transcriber() -> Transcriber:
    """Return the server-side transcriber configured via `SMMS_TRANSCRIBER_PROVIDER`."""
    if _override is not None:
        return _override
    settings = get_settings()
    if settings.transcriber_provider == "fake":
        return FakeTranscriber()
    if settings.transcriber_provider == "whisper":
        return WhisperTranscriber(model_size=settings.whisper_model)
    raise TranscriberError(
        "Server-side transcription is off when SMMS_TRANSCRIBER_PROVIDER=browser."
    )
