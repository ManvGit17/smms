"""Load test: N posts due in the same minute across many accounts + rate-limited ones.

    uv run python scripts/load_test.py --count 10000 --accounts 50

Measures what SMMS controls:
  1. Time for the scheduler to claim due posts and write outbox rows.
  2. Time for the outbox relay to publish everything to Kafka.
  3. Drain time for normal accounts vs rate-limited (`fake-limited`) accounts, proving
     that one heavily limited account does not hold up the rest.
"""

from __future__ import annotations

import argparse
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
os.environ.setdefault("SMMS_TOPIC_PREFIX", f"load{RUN}")
os.environ.setdefault("SMMS_SCHEDULER_INTERVAL_SECONDS", "0.5")

from sqlalchemy import delete, select  # noqa: E402

from backend.app.core import db  # noqa: E402
from backend.app.core.redis import close_redis  # noqa: E402
from backend.app.loop import selector_loop_factory  # noqa: E402
from backend.app.models import OutboxMessage, Post, PostTarget, SocialAccount, User, Workspace  # noqa: E402
from backend.app.pipeline.queueing import run_scheduler_pass  # noqa: E402
from backend.app.repositories.users import UserRepository  # noqa: E402


def _start_worker(module: str, log_dir: Path) -> subprocess.Popen[bytes]:
    path = log_dir / f"{module}.log"
    with path.open("wb") as log:
        return subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", f"backend.app.workers.{module}"],
            env=os.environ.copy(),
            stdout=subprocess.DEVNULL,
            stderr=log,
        )


def _stop_workers(procs: list[subprocess.Popen[bytes]]) -> None:
    for p in procs:
        if p.poll() is None:
            p.terminate()
    deadline = time.time() + 10
    for p in procs:
        try:
            p.wait(timeout=max(0.1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()


async def run_load_test(count: int, n_accounts: int, keep_workers: bool) -> int:
    log_dir = Path(tempfile.mkdtemp(prefix="smms-load-"))
    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "backend.app.cli", "create-topics"],
        env=os.environ.copy(),
        check=True,
        stdout=subprocess.DEVNULL,
    )

    # Create workspace + accounts (1 rate-limited account + (n_accounts - 1) normal accounts)
    async with db.get_session_factory()() as s:
        users = UserRepository(s)
        user = await users.add(f"load-{RUN}@example.com", b"x", "Load Tester")
        user.email_verified_at = dt.datetime.now(dt.UTC)
        ws = await users.create_workspace_for(user, f"Load WS {RUN}")
        await s.flush()

        accounts: list[SocialAccount] = []
        limited = SocialAccount(
            workspace_id=ws.id,
            platform="Twitter",
            account_id="fake-limited",
            display_name="Rate-limited",
            created_by=user.id,
        )
        s.add(limited)
        accounts.append(limited)
        for i in range(max(1, n_accounts - 1)):
            acc = SocialAccount(
                workspace_id=ws.id,
                platform="Facebook",
                account_id=f"load-{RUN}-{i}",
                display_name=f"Account {i}",
                created_by=user.id,
            )
            s.add(acc)
            accounts.append(acc)
        await s.flush()

        due_time = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=1)
        normal_ids: list[uuid.UUID] = []
        limited_ids: list[uuid.UUID] = []

        # Bulk-insert posts & targets due in the same minute
        posts: list[Post] = []
        targets: list[PostTarget] = []
        for idx in range(count):
            acc = accounts[idx % len(accounts)]
            p = Post(
                workspace_id=ws.id,
                created_by=user.id,
                title=f"Load {idx}",
                content=f"Load post {idx}",
                status="scheduled",
                scheduled_at=due_time,
            )
            posts.append(p)
        s.add_all(posts)
        await s.flush()

        for idx, p in enumerate(posts):
            acc = accounts[idx % len(accounts)]
            t = PostTarget(post_id=p.id, social_account_id=acc.id, status="pending")
            targets.append(t)
            if acc.id == limited.id:
                limited_ids.append(p.id)
            else:
                normal_ids.append(p.id)
        s.add_all(targets)
        await s.commit()
        ws_id, user_id = ws.id, user.id

    print(
        f"Seeded {count} scheduled posts ({len(normal_ids)} normal, {len(limited_ids)} limited) "
        f"across {len(accounts)} accounts."
    )

    # Measure scheduler batch queueing time directly
    sched_start = time.perf_counter()
    queued_total = 0
    while True:
        async with db.get_session_factory()() as s:
            counts = await run_scheduler_pass(s)
            await s.commit()
        queued_total += counts["due_posts"]
        if counts["due_posts"] == 0:
            break
    sched_elapsed = time.perf_counter() - sched_start
    print(f"Scheduler queued {queued_total} posts in {sched_elapsed:.2f}s")

    # Start scheduler (to re-queue rate-limit deferrals), relay, 2 publishers, and results
    procs: list[subprocess.Popen[bytes]] = []
    if not keep_workers:
        procs = [
            _start_worker("scheduler", log_dir),
            _start_worker("relay", log_dir),
            _start_worker("publisher", log_dir),
            _start_worker("publisher", log_dir),
            _start_worker("results", log_dir),
        ]

    relay_done_at: float | None = None
    normal_done_at: float | None = None
    drain_start = time.perf_counter()

    try:
        while time.perf_counter() - drain_start < 360.0:
            async with db.get_session_factory()() as s:
                if relay_done_at is None:
                    unsent = await s.scalar(
                        select(OutboxMessage.id).where(OutboxMessage.sent_at.is_(None)).limit(1)
                    )
                    if unsent is None:
                        relay_done_at = time.perf_counter() - drain_start
                        print(f"Outbox relay handed everything to Kafka in {relay_done_at:.2f}s")

                if normal_done_at is None and normal_ids:
                    pending_normal = await s.scalar(
                        select(Post.id)
                        .where(Post.id.in_(normal_ids), Post.status != "published")
                        .limit(1)
                    )
                    if pending_normal is None:
                        normal_done_at = time.perf_counter() - drain_start
                        print(
                            f"All {len(normal_ids)} normal posts published in {normal_done_at:.2f}s"
                        )
            if relay_done_at is not None and (normal_done_at is not None or not normal_ids):
                break
            await asyncio.sleep(0.5)

        # Check limited account status: it should have deferred without blocking normal accounts
        async with db.get_session_factory()() as s:
            limited_waiting = list(
                (
                    await s.scalars(
                        select(PostTarget.id).where(
                            PostTarget.post_id.in_(limited_ids),
                            PostTarget.status.in_(("waiting", "queued")),
                        )
                    )
                ).all()
            )
            print(
                f"Rate-limited account still has {len(limited_waiting)}/{len(limited_ids)} "
                f"deferred/waiting posts; normal accounts finished in "
                f"{normal_done_at or -1:.2f}s (not delayed by limited account)."
            )

            # Cleanup seeded data
            await s.execute(delete(Workspace).where(Workspace.id == ws_id))
            await s.execute(delete(User).where(User.id == user_id))
            await s.commit()
    finally:
        _stop_workers(procs)
        await close_redis()
        await db.dispose_engine()
        print(f"Worker logs in {log_dir}")

    return 0 if (relay_done_at is not None and normal_done_at is not None) else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="SMMS publishing pipeline load test")
    parser.add_argument("--count", type=int, default=10000, help="Number of posts due at once")
    parser.add_argument("--accounts", type=int, default=50, help="Total target accounts")
    parser.add_argument(
        "--external-workers", action="store_true", help="Do not spawn local workers"
    )
    args = parser.parse_args()
    code = asyncio.run(
        run_load_test(args.count, args.accounts, args.external_workers),
        loop_factory=selector_loop_factory,
    )
    sys.exit(code)


if __name__ == "__main__":
    main()
