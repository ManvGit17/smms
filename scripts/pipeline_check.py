"""Check the publishing pipeline against the real stack: Postgres, Kafka and Redis in
Docker, and the worker processes started exactly as in production.

    docker compose up -d --wait
    uv run alembic upgrade head
    uv run python scripts/pipeline_check.py

It runs the four pipeline checks and prints what it measured. Only numbers
printed by this script may be quoted in the README. It uses its own Kafka topics and
consumer groups (a unique prefix per run) and its own workspace, so it does not disturb
anything else, and it finishes by stopping every process it started.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RUN = uuid.uuid4().hex[:8]
os.environ["SMMS_TOPIC_PREFIX"] = f"check{RUN}"
os.environ["SMMS_SCHEDULER_INTERVAL_SECONDS"] = "1"
os.environ["SMMS_PUBLISH_LEASE_SECONDS"] = "8"  # short, so a killed worker is noticed quickly

from sqlalchemy import select  # noqa: E402

from backend.app.adapters.fake import FakePlatform  # noqa: E402
from backend.app.core import db  # noqa: E402
from backend.app.core.redis import get_redis  # noqa: E402
from backend.app.loop import selector_loop_factory  # noqa: E402
from backend.app.models import Post, PostTarget, PublishAttempt  # noqa: E402
from backend.app.repositories.users import UserRepository  # noqa: E402
from backend.app.services import account_service, post_service  # noqa: E402

# Worker output goes to files, kept in a folder named at the end of the run.
LOG_DIR = Path(os.environ.get("PIPELINE_CHECK_LOGS") or tempfile.mkdtemp(prefix="smms-check-"))
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOGS: dict[int, Path] = {}  # process id -> its log file
RESULTS: list[tuple[str, bool, str]] = []
PROCESSES: list[subprocess.Popen[bytes]] = []


def start(module: str) -> subprocess.Popen[bytes]:
    path = LOG_DIR / f"{module}-{len(PROCESSES)}.log"
    with path.open("wb") as log:
        proc = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", f"backend.app.workers.{module}"],
            env=os.environ.copy(),
            stdout=subprocess.DEVNULL,
            stderr=log,
        )
    LOGS[proc.pid] = path
    PROCESSES.append(proc)
    return proc


def stop_all() -> None:
    for proc in PROCESSES:
        if proc.poll() is None:
            proc.terminate()
    deadline = time.time() + 10
    for proc in PROCESSES:
        try:
            proc.wait(timeout=max(0.1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            proc.kill()


def record(name: str, ok: bool, detail: str) -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}", flush=True)


def _lines(proc: subprocess.Popen[bytes]) -> list[str]:
    return LOGS[proc.pid].read_text(encoding="utf-8", errors="replace").splitlines()


def assigned_partitions(proc: subprocess.Popen[bytes]) -> int:
    """How many partitions a worker holds now, from its last 'newly assigned' log line."""
    lines = [line for line in _lines(proc) if "Setting newly assigned partitions" in line]
    return lines[-1].count("TopicPartition(") if lines else 0


def handled(proc: subprocess.Popen[bytes]) -> int:
    """How many messages a publisher has finished (it logs one line per message)."""
    return sum(1 for line in _lines(proc) if "smms.publisher" in line and " handled " in line)


async def wait_for(check, timeout: float, every: float = 1.0):  # type: ignore[no-untyped-def]
    """Poll `check()` (an async function returning a truthy value) until it is truthy."""
    start = time.time()
    while time.time() - start < timeout:
        value = await check()
        if value:
            return value, time.time() - start
        await asyncio.sleep(every)
    return None, time.time() - start


async def target_states(post_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    async with db.get_session_factory()() as session:
        rows = await session.execute(
            select(PostTarget.post_id, PostTarget.status).where(PostTarget.post_id.in_(post_ids))
        )
        out: dict[uuid.UUID, list[str]] = {}
        for post_id, status in rows:
            out.setdefault(post_id, []).append(status)
        return out


async def all_published(post_ids: list[uuid.UUID]) -> bool:
    states = await target_states(post_ids)
    return len(states) == len(post_ids) and all(
        s == ["published"] * len(s) for s in states.values()
    )


async def make_workspace() -> tuple[uuid.UUID, uuid.UUID]:
    async with db.get_session_factory()() as session:
        users = UserRepository(session)
        user = await users.add(f"check-{RUN}@example.com", b"x", "Pipeline check")
        user.email_verified_at = dt.datetime.now(dt.UTC)
        workspace = await users.create_workspace_for(user, "Pipeline check")
        await session.commit()
        return user.id, workspace.id


async def new_post(workspace_id, user_id, account_ids, content, publish=True):  # type: ignore[no-untyped-def]
    async with db.get_session_factory()() as session:
        post = await post_service.create_draft(
            session, workspace_id, user_id, "check", content, account_ids
        )
        if publish:
            await post_service.publish_post(session, workspace_id, user_id, post.id)
        await session.commit()
        return post.id


async def connect(workspace_id, user_id, *ids):  # type: ignore[no-untyped-def]
    async with db.get_session_factory()() as session:
        accounts = [
            await account_service.connect_account(
                session, workspace_id, user_id, "Facebook", f"{a}", a
            )
            for a in ids
        ]
        await session.commit()
        return [a.id for a in accounts]


async def main() -> int:
    platform = FakePlatform(get_redis())
    user_id, workspace_id = await make_workspace()

    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "backend.app.cli", "create-topics"],
        env=os.environ.copy(),
        check=True,
        stdout=subprocess.DEVNULL,
    )

    for module in ("scheduler", "relay", "results"):
        start(module)
    publisher_a = start("publisher")
    await asyncio.sleep(5)  # let the consumers join their groups

    # ---- 1. a scheduled post publishes by itself ---------------------------------
    (acc,) = await connect(workspace_id, user_id, f"sched-{RUN}")
    await platform.clear(f"sched-{RUN}")
    post_id = await new_post(workspace_id, user_id, [acc], "scheduled", publish=False)
    async with db.get_session_factory()() as session:
        await post_service.schedule_post(
            session, workspace_id, user_id, post_id,
            dt.datetime.now(dt.UTC) + dt.timedelta(seconds=60),
        )  # fmt: skip
        await session.commit()
    ok, took = await wait_for(lambda: all_published([post_id]), 150)
    posts = await platform.posts(f"sched-{RUN}")
    record(
        "1 scheduled post publishes with no manual action",
        bool(ok) and len(posts) == 1,
        f"published after {took:.0f}s (scheduled 60s ahead); platform has {len(posts)} post(s)",
    )

    # ---- 2. kill the publisher mid-run: nothing lost, nothing duplicated ---------
    slow = "fake-slow-6"
    await platform.clear(slow)
    (acc,) = await connect(workspace_id, user_id, slow)
    ids = [await new_post(workspace_id, user_id, [acc], f"kill-{i}") for i in range(3)]

    async def in_flight() -> bool:
        async with db.get_session_factory()() as session:
            return bool(
                await session.scalar(
                    select(PostTarget.id).where(
                        PostTarget.post_id.in_(ids), PostTarget.status == "publishing"
                    )
                )
            )

    seen, _ = await wait_for(in_flight, 60, every=0.3)
    publisher_a.kill()  # no chance to clean up, like a crash or a power cut
    publisher_a.wait()
    killed_mid_call = bool(seen)
    publisher_b = start("publisher")
    ok, took = await wait_for(lambda: all_published(ids), 150)
    posts = await platform.posts(slow)
    record(
        "2 killing the publisher loses nothing and duplicates nothing",
        bool(ok) and killed_mid_call and len(posts) == 3,
        f"killed while a post was publishing={killed_mid_call}; all 3 published after "
        f"{took:.0f}s; platform has {len(posts)} posts for 3 requested",
    )

    # ---- 3. two publishers at once do not double-publish -------------------------
    publisher_c = start("publisher")  # now two are running

    async def both_hold_partitions() -> bool:
        counts = [assigned_partitions(publisher_b), assigned_partitions(publisher_c)]
        return all(c > 0 for c in counts) and sum(counts) == 3

    balanced, _ = await wait_for(both_hold_partitions, 60)
    before_b, before_c = handled(publisher_b), handled(publisher_c)
    names = [f"multi-{RUN}-{i}" for i in range(6)]
    accounts = await connect(workspace_id, user_id, *names)
    for n in names:
        await platform.clear(n)
    ids = []
    for round_no in range(3):
        for a in accounts:
            ids.append(await new_post(workspace_id, user_id, [a], f"multi-{round_no}"))
    ok, took = await wait_for(lambda: all_published(ids), 120)
    counts = [len(await platform.posts(n)) for n in names]
    by_b, by_c = handled(publisher_b) - before_b, handled(publisher_c) - before_c
    record(
        "3 two publishers do not double-publish",
        bool(ok) and bool(balanced) and counts == [3] * 6 and by_b > 0 and by_c > 0,
        f"both held partitions: {bool(balanced)}; 18 posts to 6 accounts, all published in "
        f"{took:.0f}s; platform posts per account: {counts} (expected 3 each); "
        f"messages handled by publisher B and C since they were both running: {by_b} and {by_c}",
    )

    # ---- 4. a permanently failing post fails with its error and can be retried ---
    (acc,) = await connect(workspace_id, user_id, "fake-always-perm")
    post_id = await new_post(workspace_id, user_id, [acc], "will fail")

    async def failed_with_error() -> str | None:
        async with db.get_session_factory()() as session:
            post = await post_service.get_post(session, workspace_id, post_id)
            return post.targets[0].error if post.status == "failed" else None

    error, _ = await wait_for(failed_with_error, 60)
    async with db.get_session_factory()() as session:
        await post_service.retry_post(session, workspace_id, user_id, post_id)
        await session.commit()

    async def failed_twice() -> int | None:
        async with db.get_session_factory()() as session:
            post = await post_service.get_post(session, workspace_id, post_id)
            ok = post.status == "failed" and post.targets[0].attempt_count == 2
            return post.targets[0].attempt_count if ok else None

    twice, _ = await wait_for(failed_twice, 60)
    async with db.get_session_factory()() as session:
        n_attempts = len(
            (
                await session.scalars(
                    select(PublishAttempt).join(PostTarget).where(PostTarget.post_id == post_id)
                )
            ).all()
        )
        post = (await session.scalars(select(Post).where(Post.id == post_id))).one()
    record(
        "4 a permanent failure shows its error and can be retried",
        bool(error) and twice == 2 and n_attempts == 2,
        f"error shown: {error!r}; after retry it was attempted again "
        f"({n_attempts} attempts recorded), final status {post.status}",
    )
    return 0 if all(ok for _, ok, _ in RESULTS) else 1


if __name__ == "__main__":
    code = 1
    try:
        code = asyncio.run(main(), loop_factory=selector_loop_factory)
    finally:
        stop_all()
    print(f"\n{sum(1 for _, ok, _ in RESULTS if ok)} of {len(RESULTS)} checks passed")
    sys.exit(code)
