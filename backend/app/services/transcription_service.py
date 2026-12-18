"""Transcription service: validates audio, runs background transcription, deletes audio."""

from __future__ import annotations

import io
import json
import uuid
from dataclasses import dataclass
from typing import Literal

from backend.app.core.audio_types import (
    ALLOWED_AUDIO_EXTENSIONS,
    ALLOWED_AUDIO_TYPES,
    audio_duration_seconds,
    sniff_audio,
)
from backend.app.core.errors import NotFound, PayloadTooLarge, ServiceUnavailable, UploadRejected
from backend.app.core.redis import get_redis
from backend.app.core.settings import get_settings
from backend.app.core.storage import get_storage
from backend.app.transcribers.base import TranscriberError
from backend.app.transcribers.registry import get_transcriber

JOB_TTL_SECONDS = 3600


def _job_key(workspace_id: uuid.UUID, job_id: uuid.UUID) -> str:
    return f"smms:transcription:{workspace_id}:{job_id}"


@dataclass(frozen=True)
class ProviderInfo:
    provider: Literal["browser", "whisper", "fake"]
    server_upload_enabled: bool
    max_audio_bytes: int
    max_audio_seconds: int
    privacy_note: str


def provider_info() -> ProviderInfo:
    settings = get_settings()
    provider = settings.transcriber_provider
    if provider == "browser":
        privacy = (
            "Browser speech recognition: audio stays off SMMS servers, though your browser "
            "may send audio to its speech vendor."
        )
    elif provider == "whisper":
        privacy = (
            f"Local Whisper ({settings.whisper_model} on CPU): audio is uploaded to this "
            "SMMS server, transcribed locally, and deleted immediately afterwards."
        )
    else:
        privacy = (
            "Server transcriber (test mode): audio is uploaded, transcribed, and deleted "
            "immediately afterwards."
        )
    return ProviderInfo(
        provider=provider,
        server_upload_enabled=provider != "browser",
        max_audio_bytes=settings.max_audio_bytes,
        max_audio_seconds=settings.max_audio_seconds,
        privacy_note=privacy,
    )


def validate_audio_upload(filename: str, data: bytes) -> tuple[str, str]:
    """Validate audio size, content bytes, extension, and duration. Returns (ext, mime)."""
    settings = get_settings()
    if len(data) == 0:
        raise UploadRejected("The audio file is empty.")
    if len(data) > settings.max_audio_bytes:
        mb = settings.max_audio_bytes // (1024 * 1024)
        raise PayloadTooLarge(f"Audio uploads are limited to {mb} MB.")

    kind = sniff_audio(data[:32])
    if kind is None:
        raise UploadRejected("Unsupported audio format. Use WAV, WebM, OGG, MP3, or M4A.")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext and ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise UploadRejected("Unsupported audio file extension.")

    duration = audio_duration_seconds(data, kind)
    if duration is not None and duration > settings.max_audio_seconds:
        raise UploadRejected(
            f"Audio duration ({duration:.1f}s) exceeds the {settings.max_audio_seconds}s limit."
        )
    return ALLOWED_AUDIO_TYPES[kind]


async def enqueue_transcription(
    workspace_id: uuid.UUID,
    filename: str,
    data: bytes,
    language: str = "en",
) -> tuple[uuid.UUID, str, str]:
    """Stage audio temporarily in object storage and create a pending job.
    Returns (job_id, temp_object_key, mime_type)."""
    try:
        transcriber = get_transcriber()
    except TranscriberError as e:
        raise ServiceUnavailable(str(e)) from e

    ext, mime = validate_audio_upload(filename, data)
    job_id = uuid.uuid4()
    temp_key = f"tmp-audio/{workspace_id}/{job_id}.{ext}"
    get_storage().put(temp_key, io.BytesIO(data), mime)

    await get_redis().set(
        _job_key(workspace_id, job_id),
        json.dumps(
            {
                "job_id": str(job_id),
                "status": "pending",
                "provider": transcriber.provider_name,
                "transcript": None,
                "error": None,
                "language": language,
            }
        ),
        ex=JOB_TTL_SECONDS,
    )
    return job_id, temp_key, mime


async def process_transcription_job(
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    temp_key: str,
    mime: str,
    language: str = "en",
) -> None:
    """Run transcription in the background and ALWAYS delete the temporary audio."""
    storage = get_storage()
    redis = get_redis()
    provider = "unknown"
    try:
        transcriber = get_transcriber()
        provider = transcriber.provider_name
        audio_bytes, _ = storage.get(temp_key)
        transcript = await transcriber.transcribe(audio_bytes, mime, language)
        payload = {
            "job_id": str(job_id),
            "status": "ready",
            "provider": provider,
            "transcript": transcript,
            "error": None,
        }
    except (TranscriberError, Exception) as e:
        payload = {
            "job_id": str(job_id),
            "status": "failed",
            "provider": provider,
            "transcript": None,
            "error": str(e),
        }
    finally:
        # Audio is never retained, whether transcription succeeded or failed.
        storage.delete(temp_key)

    await redis.set(_job_key(workspace_id, job_id), json.dumps(payload), ex=JOB_TTL_SECONDS)


async def get_transcription_job(
    workspace_id: uuid.UUID, job_id: uuid.UUID
) -> dict[str, str | None]:
    raw = await get_redis().get(_job_key(workspace_id, job_id))
    if raw is None:
        raise NotFound("Transcription job not found or expired.")
    return dict(json.loads(raw))
