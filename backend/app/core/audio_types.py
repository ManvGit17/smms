"""Audio file verification by content (magic bytes) and duration checks."""

from __future__ import annotations

import io
import wave

ALLOWED_AUDIO_TYPES: dict[str, tuple[str, str]] = {
    "wav": ("wav", "audio/wav"),
    "webm": ("webm", "audio/webm"),
    "ogg": ("ogg", "audio/ogg"),
    "mp3": ("mp3", "audio/mpeg"),
    "m4a": ("m4a", "audio/mp4"),
}

ALLOWED_AUDIO_EXTENSIONS = {"wav", "webm", "ogg", "oga", "mp3", "m4a", "mp4"}


def sniff_audio(header: bytes) -> str | None:
    """Identify an audio format from its leading bytes, or None if not allowed."""
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return "wav"
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if header.startswith(b"OggS"):
        return "ogg"
    if header.startswith(b"ID3") or (
        len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
    ):
        return "mp3"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return "m4a"
    return None


def audio_duration_seconds(data: bytes, audio_type: str) -> float | None:
    """Measure duration when readable directly from headers (currently WAV). Returns None
    for compressed container formats without an external decoder."""
    if audio_type != "wav":
        return None
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            rate = w.getframerate()
            if rate <= 0:
                return None
            return w.getnframes() / float(rate)
    except Exception:
        return None
