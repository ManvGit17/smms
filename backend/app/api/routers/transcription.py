"""Voice transcription endpoints: provider config, audio upload, and job polling."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Form, UploadFile, status

from backend.app.api.deps import require
from backend.app.core.ai_adapter import is_ai_enabled
from backend.app.core.errors import PayloadTooLarge
from backend.app.core.permissions import Permission
from backend.app.core.principal import Principal
from backend.app.core.settings import get_settings
from backend.app.schemas.common import error_responses
from backend.app.schemas.composer import TranscriptionConfigOut, TranscriptionJobOut
from backend.app.services import transcription_service

router = APIRouter(prefix="/transcription", tags=["transcription"])

Editor = Annotated[Principal, require(Permission.EDIT_POSTS)]


@router.get(
    "/config",
    response_model=TranscriptionConfigOut,
    summary="Active voice transcription and AI composer configuration",
    responses=error_responses(401, 403),
)
async def get_config(_: Editor) -> TranscriptionConfigOut:
    info = transcription_service.provider_info()
    return TranscriptionConfigOut(
        provider=info.provider,
        server_upload_enabled=info.server_upload_enabled,
        max_audio_bytes=info.max_audio_bytes,
        max_audio_seconds=info.max_audio_seconds,
        privacy_note=info.privacy_note,
        ai_adapt_enabled=is_ai_enabled(),
    )


@router.post(
    "/upload",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=TranscriptionJobOut,
    summary="Upload audio for server-side transcription (deleted immediately after)",
    responses=error_responses(401, 403, 413, 422, 503),
)
async def upload_audio(
    file: UploadFile,
    background: BackgroundTasks,
    principal: Editor,
    language: Annotated[str, Form(max_length=16)] = "en",
) -> TranscriptionJobOut:
    max_bytes = get_settings().max_audio_bytes
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        mb = max_bytes // (1024 * 1024)
        raise PayloadTooLarge(f"Audio uploads are limited to {mb} MB.")

    job_id, temp_key, mime = await transcription_service.enqueue_transcription(
        principal.workspace_id,
        file.filename or "recording.wav",
        data,
        language,
    )
    background.add_task(
        transcription_service.process_transcription_job,
        principal.workspace_id,
        job_id,
        temp_key,
        mime,
        language,
    )
    info = transcription_service.provider_info()
    return TranscriptionJobOut(
        job_id=job_id,
        status="pending",
        provider=info.provider,
    )


@router.get(
    "/{job_id}",
    response_model=TranscriptionJobOut,
    summary="Poll transcription job status",
    responses=error_responses(401, 403, 404),
)
async def get_transcription_status(job_id: uuid.UUID, principal: Editor) -> TranscriptionJobOut:
    job = await transcription_service.get_transcription_job(principal.workspace_id, job_id)
    st = job["status"]
    status_val = "ready" if st == "ready" else ("failed" if st == "failed" else "pending")
    return TranscriptionJobOut(
        job_id=job_id,
        status=status_val,
        provider=str(job["provider"] or "unknown"),
        transcript=job.get("transcript"),
        error=job.get("error"),
    )
