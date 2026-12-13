"""Posts: drafts, scheduling, publishing, retrying, and their media."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Query, Response, UploadFile, status

from backend.app.api.deps import SessionDep, require
from backend.app.core.errors import PayloadTooLarge
from backend.app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT
from backend.app.core.permissions import Permission
from backend.app.core.principal import Principal
from backend.app.core.settings import MAX_UPLOAD_BYTES
from backend.app.schemas.common import Page, PostStatus, error_responses
from backend.app.schemas.posts import (
    PostCreate,
    PostOut,
    PostUpdate,
    ResolveRequest,
    ScheduleRequest,
)
from backend.app.services import post_service
from backend.app.services.post_service import UploadedFile

router = APIRouter(prefix="/posts", tags=["posts"])

Reader = Annotated[Principal, require(Permission.VIEW_WORKSPACE)]
Editor = Annotated[Principal, require(Permission.EDIT_POSTS)]


@router.get(
    "",
    response_model=Page[PostOut],
    summary="List posts",
    description=(
        "Filter with repeated `status` parameters. `sort=created_desc` (default) lists "
        "newest first; `sort=scheduled_asc` lists the soonest scheduled first."
    ),
    responses=error_responses(401, 403, 422),
)
async def list_posts(
    principal: Reader,
    session: SessionDep,
    status_filter: Annotated[list[PostStatus] | None, Query(alias="status")] = None,
    sort: Literal["created_desc", "scheduled_asc"] = "created_desc",
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> Page[PostOut]:
    statuses = status_filter or list(get_args(PostStatus))
    page = await post_service.list_posts(
        session, principal.workspace_id, statuses, sort, cursor, limit
    )
    return Page[PostOut](
        items=[PostOut.from_post(p) for p in page.items], next_cursor=page.next_cursor
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=PostOut,
    summary="Create a draft",
    description="Add files with `POST /posts/{id}/media`, then schedule or publish it.",
    responses=error_responses(401, 403, 422),
)
async def create_post(body: PostCreate, principal: Editor, session: SessionDep) -> PostOut:
    post = await post_service.create_draft(
        session, principal.workspace_id, principal.user_id, body.title, body.content,
        body.account_ids,
    )  # fmt: skip
    return PostOut.from_post(post)


@router.get(
    "/{post_id}",
    response_model=PostOut,
    summary="One post",
    responses=error_responses(401, 403, 404),
)
async def get_post(post_id: uuid.UUID, principal: Reader, session: SessionDep) -> PostOut:
    return PostOut.from_post(await post_service.get_post(session, principal.workspace_id, post_id))


@router.patch(
    "/{post_id}",
    response_model=PostOut,
    summary="Edit a draft or scheduled post",
    responses=error_responses(401, 403, 404, 409, 422),
)
async def update_post(
    post_id: uuid.UUID, body: PostUpdate, principal: Editor, session: SessionDep
) -> PostOut:
    post = await post_service.update_post(
        session, principal.workspace_id, principal.user_id, post_id,
        body.title, body.content, body.account_ids,
    )  # fmt: skip
    return PostOut.from_post(post)


@router.delete(
    "/{post_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Delete a draft or scheduled post",
    responses=error_responses(401, 403, 404, 409),
)
async def delete_post(post_id: uuid.UUID, principal: Editor, session: SessionDep) -> Response:
    await post_service.delete_post(session, principal.workspace_id, principal.user_id, post_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{post_id}/schedule",
    response_model=PostOut,
    summary="Schedule a post, or move it to a new time",
    description="The time must include a UTC offset and be in the future.",
    responses=error_responses(401, 403, 404, 409, 422),
)
async def schedule_post(
    post_id: uuid.UUID, body: ScheduleRequest, principal: Editor, session: SessionDep
) -> PostOut:
    post = await post_service.schedule_post(
        session, principal.workspace_id, principal.user_id, post_id, body.scheduled_at
    )
    return PostOut.from_post(post)


@router.post(
    "/{post_id}/publish",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=PostOut,
    summary="Publish a post now",
    description=(
        "Accepts the post for publishing and returns it as `queued`; nothing is sent to a "
        "platform inside this request. A background pipeline sends it, retries transient "
        "failures with back-off, and records the outcome. Poll `GET /posts/{id}` to follow it."
    ),
    responses=error_responses(401, 403, 404, 409, 422),
)
async def publish_post(post_id: uuid.UUID, principal: Editor, session: SessionDep) -> PostOut:
    post = await post_service.publish_post(
        session, principal.workspace_id, principal.user_id, post_id
    )
    return PostOut.from_post(post)


@router.post(
    "/{post_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=PostOut,
    summary="Retry a failed post",
    description=(
        "Queues the failed targets again with a fresh attempt budget; "
        "published ones are left alone."
    ),
    responses=error_responses(401, 403, 404, 409),
)
async def retry_post(post_id: uuid.UUID, principal: Editor, session: SessionDep) -> PostOut:
    post = await post_service.retry_post(
        session, principal.workspace_id, principal.user_id, post_id
    )
    return PostOut.from_post(post)


@router.post(
    "/{post_id}/targets/{target_id}/resolve",
    response_model=PostOut,
    summary="Decide a target that needs review",
    description=(
        "When the platform could not say whether a post went out (`needs_review`), say "
        "whether it did. `posted: true` records it as published; `posted: false` sends it again."
    ),
    responses=error_responses(401, 403, 404, 409, 422),
)
async def resolve_target(
    post_id: uuid.UUID,
    target_id: uuid.UUID,
    body: ResolveRequest,
    principal: Editor,
    session: SessionDep,
) -> PostOut:
    post = await post_service.resolve_target(
        session, principal.workspace_id, principal.user_id, post_id, target_id, body.posted
    )
    return PostOut.from_post(post)


async def _read_uploads(files: list[UploadFile]) -> list[UploadedFile]:
    """Read the files, giving up as soon as the total passes the limit, so a huge upload
    is never fully held in memory."""
    total = 0
    out: list[UploadedFile] = []
    for f in files:
        data = await f.read(MAX_UPLOAD_BYTES - total + 1)
        total += len(data)
        if total > MAX_UPLOAD_BYTES:
            raise PayloadTooLarge(f"Uploads are limited to {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
        out.append(UploadedFile(f.filename or "", data))
    return out


@router.post(
    "/{post_id}/media",
    response_model=PostOut,
    status_code=status.HTTP_201_CREATED,
    summary="Attach images or videos",
    description=(
        "Multipart form with one or more `files`. JPEG, PNG, GIF, WebP, MP4, MOV or WebM, "
        "judged by the file's content, up to 25 MB in total. One bad file rejects the lot."
    ),
    responses=error_responses(401, 403, 404, 409, 413, 422),
)
async def add_media(
    post_id: uuid.UUID, files: list[UploadFile], principal: Editor, session: SessionDep
) -> PostOut:
    post = await post_service.add_media(
        session, principal.workspace_id, principal.user_id, post_id, await _read_uploads(files)
    )
    return PostOut.from_post(post)


@router.delete(
    "/{post_id}/media/{media_id}",
    response_model=PostOut,
    summary="Remove one attached file",
    responses=error_responses(401, 403, 404, 409),
)
async def remove_media(
    post_id: uuid.UUID, media_id: uuid.UUID, principal: Editor, session: SessionDep
) -> PostOut:
    post = await post_service.remove_media(
        session, principal.workspace_id, principal.user_id, post_id, media_id
    )
    return PostOut.from_post(post)
