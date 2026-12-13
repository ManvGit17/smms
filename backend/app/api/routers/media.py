"""Download an uploaded file."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Response

from backend.app.api.deps import SessionDep, require
from backend.app.core.permissions import Permission
from backend.app.core.principal import Principal
from backend.app.schemas.common import error_responses
from backend.app.services import post_service

router = APIRouter(prefix="/media", tags=["media"])


@router.get(
    "/{asset_id}",
    summary="Download a file",
    description=(
        "Only members of the workspace that owns the file can download it. Another "
        "workspace's file gets the same 404 as one that does not exist."
    ),
    response_class=Response,
    responses={
        200: {
            "description": "The file, with its own content type.",
            "content": {"image/*": {}, "video/*": {}},
        },
        **error_responses(401, 403, 404),
    },
)
async def get_media(
    asset_id: uuid.UUID,
    principal: Annotated[Principal, require(Permission.VIEW_WORKSPACE)],
    session: SessionDep,
) -> Response:
    data, mime = await post_service.read_media(session, principal.workspace_id, asset_id)
    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=3600"},
    )
