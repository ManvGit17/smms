"""Live updates over Server-Sent Events."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from backend.app.api.deps import SessionDep, require
from backend.app.core.permissions import Permission
from backend.app.core.principal import Principal
from backend.app.core.redis import get_redis
from backend.app.pipeline.live import channel
from backend.app.schemas.common import error_responses

router = APIRouter(prefix="/events", tags=["events"])

HEARTBEAT_SECONDS = 15.0


async def stream(request: Request, principal: Principal) -> AsyncIterator[str]:
    pubsub = get_redis().pubsub()
    await pubsub.subscribe(channel(principal.workspace_id))
    try:
        yield "retry: 3000\n\n"  # if the connection drops, the browser retries after 3 s
        yield "event: ready\ndata: {}\n\n"
        loop = asyncio.get_running_loop()
        last_sent = loop.time()
        while not await request.is_disconnected():
            message = await pubsub.get_message(
                ignore_subscribe_messages=True, timeout=HEARTBEAT_SECONDS
            )
            if message is None:
                if loop.time() - last_sent >= HEARTBEAT_SECONDS:
                    last_sent = loop.time()
                    yield ": keep-alive\n\n"  # stops proxies closing an idle connection
                continue
            last_sent = loop.time()
            data = json.loads(message["data"])
            yield f"event: {data.get('type', 'message')}\ndata: {json.dumps(data)}\n\n"
    except asyncio.CancelledError:
        raise
    finally:
        await pubsub.aclose()


@router.get(
    "",
    summary="Live updates",
    description=(
        "A Server-Sent Events stream of changes to this workspace's posts. Each "
        "`post.changed` event names the post and its new status; fetch the post for the "
        "details. Events can be missed, so also refresh when the stream (re)connects."
    ),
    response_class=StreamingResponse,
    responses={
        200: {"description": "An event stream.", "content": {"text/event-stream": {}}},
        **error_responses(401, 403),
    },
)
async def events(
    request: Request,
    principal: Annotated[Principal, require(Permission.VIEW_WORKSPACE)],
    session: SessionDep,
) -> StreamingResponse:
    await session.rollback()  # do not hold a database connection for the whole stream
    return StreamingResponse(
        stream(request, principal),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
