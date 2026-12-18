"""Optional local Whisper transcriber running on CPU (no GPU, no paid key)."""

from __future__ import annotations

import asyncio
import os
import tempfile

from backend.app.transcribers.base import TranscriberError


class WhisperTranscriber:
    provider_name = "whisper"

    def __init__(self, model_size: str = "tiny") -> None:
        self._model_size = model_size
        self._model: object | None = None

    def _load_model(self) -> object:
        if self._model is None:
            try:
                from faster_whisper import WhisperModel  # type: ignore[import-not-found]
            except ImportError as e:
                raise TranscriberError(
                    "Local Whisper is not installed (install optional extra `whisper`)."
                ) from e
            # CPU-only, int8 quantized so memory stays modest.
            self._model = WhisperModel(self._model_size, device="cpu", compute_type="int8")
        return self._model

    def _transcribe_sync(self, audio: bytes, suffix: str, language: str) -> str:
        model = self._load_model()
        fd, path = tempfile.mkstemp(suffix=suffix)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(audio)
            segments, _info = model.transcribe(path, language=language)  # type: ignore[attr-defined]
            return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        except TranscriberError:
            raise
        except Exception as e:
            raise TranscriberError(f"Whisper failed: {e}") from e
        finally:
            if os.path.exists(path):
                os.unlink(path)

    async def transcribe(self, audio: bytes, mime_type: str, language: str = "en") -> str:
        ext_map = {
            "audio/wav": ".wav",
            "audio/webm": ".webm",
            "audio/ogg": ".ogg",
            "audio/mpeg": ".mp3",
            "audio/mp4": ".m4a",
        }
        suffix = ext_map.get(mime_type, ".audio")
        return await asyncio.to_thread(self._transcribe_sync, audio, suffix, language)
