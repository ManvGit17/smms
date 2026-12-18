"""Deterministic fake transcriber for automated tests."""

from __future__ import annotations

from backend.app.transcribers.base import TranscriberError


class FakeTranscriber:
    provider_name = "fake"

    def __init__(
        self, transcript: str = "Launching our spring product update this Friday!"
    ) -> None:
        self._transcript = transcript

    async def transcribe(self, audio: bytes, mime_type: str, language: str = "en") -> str:
        if b"FAIL_TRANSCRIBE" in audio:
            raise TranscriberError("Simulated transcription failure.")
        return self._transcript
