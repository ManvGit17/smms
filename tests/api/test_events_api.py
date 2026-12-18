"""Live updates: who may listen, and that a change reaches the stream."""

import asyncio
import json
import uuid

import pytest

from backend.app.api.routers.events import stream
from backend.app.core.principal import Principal
from backend.app.core.redis import set_redis
from backend.app.pipeline.live import channel, notify_post_changed
from tests.conftest import API
from tests.pipeline.conftest import REDIS_TEST_URL, redis_client  # noqa: F401


class Request:
    def __init__(self) -> None:
        self.closed = False

    async def is_disconnected(self) -> bool:
        return self.closed


async def test_the_stream_needs_a_login(client):
    assert (await client.get(f"{API}/events")).status_code == 401


async def test_a_change_reaches_the_stream_and_only_its_own_workspace(
    redis_client,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr("backend.app.api.routers.events.HEARTBEAT_SECONDS", 0.5)
    set_redis(redis_client)
    try:
        mine, other = uuid.uuid4(), uuid.uuid4()
        principal = Principal(
            user_id=uuid.uuid4(), workspace_id=mine, role="Client", email="a@b.c", name="A",
            timezone="UTC", access_jti="x",
        )  # fmt: skip
        request = Request()
        events = stream(request, principal)  # type: ignore[arg-type]
        assert (await anext(events)).startswith("retry:")
        assert "event: ready" in await anext(events)

        post_id = uuid.uuid4()
        await notify_post_changed(redis_client, other, uuid.uuid4(), "published")  # not ours
        await notify_post_changed(redis_client, mine, post_id, "published")
        chunk = await asyncio.wait_for(anext(events), 5)
        assert chunk.startswith("event: post.changed")
        data = json.loads(chunk.split("data: ", 1)[1])
        assert data == {"type": "post.changed", "post_id": str(post_id), "status": "published"}

        request.closed = True
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(anext(events), 5)
    finally:
        set_redis(None)


async def test_a_redis_failure_never_breaks_the_caller():
    class Broken:
        async def publish(self, *_):
            raise ConnectionError("down")

    await notify_post_changed(Broken(), uuid.uuid4(), uuid.uuid4(), "failed")  # type: ignore[arg-type]
    assert channel(uuid.UUID(int=1)).startswith("smms:live:")
