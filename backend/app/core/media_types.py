"""Identify uploaded media by its content (magic bytes), not by its name.

A file's extension and the browser's Content-Type are chosen by the client, so an
attacker can call an HTML or SVG file "cat.jpg". The first bytes of real image and
video formats are fixed by their specifications, so we check those instead.
"""

from __future__ import annotations

# type -> (canonical extension, MIME type)
ALLOWED_TYPES: dict[str, tuple[str, str]] = {
    "jpeg": ("jpg", "image/jpeg"),
    "png": ("png", "image/png"),
    "gif": ("gif", "image/gif"),
    "webp": ("webp", "image/webp"),
    "mp4": ("mp4", "video/mp4"),
    "mov": ("mov", "video/quicktime"),
    "webm": ("webm", "video/webm"),
}

ALLOWED_EXTENSIONS = {"jpg", "jpeg", "png", "gif", "webp", "mp4", "m4v", "mov", "webm"}

# Bytes needed to recognise every type above.
HEADER_BYTES = 32


def sniff(header: bytes) -> str | None:
    """Return the media type for these leading bytes, or None if not allowed."""
    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"
    if header[:4] == b"\x1a\x45\xdf\xa3":  # EBML header: WebM (and Matroska)
        return "webm"
    if header[4:8] == b"ftyp":  # ISO base media file: MP4 / QuickTime
        brand = header[8:12]
        return "mov" if brand == b"qt  " else "mp4"
    return None


def extension_matches(filename: str, media_type: str) -> bool:
    """The extension the user gave must agree with what the bytes say."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        return False
    groups = {
        "jpeg": {"jpg", "jpeg"},
        "png": {"png"},
        "gif": {"gif"},
        "webp": {"webp"},
        "mp4": {"mp4", "m4v"},
        "mov": {"mov", "mp4"},
        "webm": {"webm"},
    }
    return ext in groups[media_type]
