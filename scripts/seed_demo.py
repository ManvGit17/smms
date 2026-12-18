"""Idempotent demo data seeder for local and Docker demos.

    uv run python scripts/seed_demo.py

Creates a demo user (`demo@smms.local`, password set via `SMMS_DEMO_PASSWORD` or
`demo-password-change-me-15`), connects two fake accounts, and seeds a draft, a
scheduled post, and a published post with an initial metric snapshot.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.app.core import db, security  # noqa: E402
from backend.app.loop import selector_loop_factory  # noqa: E402
from backend.app.pipeline.queueing import apply_post_status  # noqa: E402
from backend.app.repositories.analytics import upsert_snapshot  # noqa: E402
from backend.app.repositories.users import UserRepository  # noqa: E402
from backend.app.services import account_service, post_service  # noqa: E402


async def seed() -> None:
    email = "demo@smms.local"
    password = os.environ.get("SMMS_DEMO_PASSWORD", "demo-password-change-me-15")
    try:
        async with db.get_session_factory()() as session:
            users = UserRepository(session)
            if await users.get_by_email(email) is not None:
                print("demo data already seeded")
                return

            user = await users.add(email, security.hash_password(password), "Demo Admin")
            user.email_verified_at = dt.datetime.now(dt.UTC)
            ws = await users.create_workspace_for(user, "Acme Demo Workspace")

            fb = await account_service.connect_account(
                session, ws.id, user.id, "Facebook", "demo-fb-page", "Acme Facebook"
            )
            tw = await account_service.connect_account(
                session, ws.id, user.id, "Twitter", "demo-x-handle", "Acme on X"
            )

            await post_service.create_draft(
                session,
                ws.id,
                user.id,
                "Product teaser",
                "Drafting next week's announcement.",
                [fb.id],
            )
            sched = await post_service.create_draft(
                session,
                ws.id,
                user.id,
                "Weekend launch",
                "Launching Saturday at 10 AM!",
                [fb.id, tw.id],
            )
            await post_service.schedule_post(
                session,
                ws.id,
                user.id,
                sched.id,
                dt.datetime.now(dt.UTC) + dt.timedelta(days=2),
            )

            pub = await post_service.create_draft(
                session, ws.id, user.id, "Welcome post", "Hello from SMMS!", [fb.id]
            )
            pub.targets[0].status = "published"
            pub.targets[0].platform_post_id = "demo-fb-post-1"
            apply_post_status(pub, dt.datetime.now(dt.UTC) - dt.timedelta(hours=3))
            await upsert_snapshot(
                session,
                "demo-fb-post-1",
                {"likes": 240, "comments": 18, "shares": 9, "reach": 4800},
                dt.datetime.now(dt.UTC) - dt.timedelta(hours=1),
            )
            await session.commit()
            print("seeded demo workspace for", email)
    finally:
        await db.dispose_engine()


if __name__ == "__main__":
    asyncio.run(seed(), loop_factory=selector_loop_factory)
