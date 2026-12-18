"""The migrations produce the schema the models describe, and the database behaves
correctly under real concurrency."""

import asyncio

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, inspect, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.app.core.errors import Unauthorized
from backend.app.models import Post, RefreshToken, User, Workspace, WorkspaceMember
from backend.app.repositories.users import UserRepository
from backend.app.services import auth_service, post_service, session_service
from tests.conftest import GOOD_PASSWORD

EXPECTED_TABLES = {
    "alembic_version",
    "audit_log",
    "invitations",
    "media_assets",
    "oauth_tokens",
    "outbox",
    "post_metrics",
    "post_metrics_daily",
    "post_targets",
    "posts",
    "publish_attempts",
    "refresh_tokens",
    "social_accounts",
    "users",
    "workspace_members",
    "workspaces",
}


async def tables(engine) -> set[str]:
    async with engine.connect() as conn:
        return set(await conn.run_sync(lambda c: inspect(c).get_table_names()))


class TestMigrations:
    async def test_upgrade_head_builds_every_table(self, migrated_engine):
        assert await tables(migrated_engine) == EXPECTED_TABLES

    async def test_models_and_migrations_agree(self, migrated_engine):
        """`alembic check` fails if a model changed without a migration."""
        await asyncio.to_thread(command.check, Config("alembic.ini"))

    async def test_every_timestamp_column_is_timestamptz(self, migrated_engine):
        async with migrated_engine.connect() as conn:
            rows = (
                await conn.execute(
                    text(
                        "select table_name, column_name, data_type from information_schema.columns "
                        "where table_schema = 'public' and data_type like 'timestamp%'"
                    )
                )
            ).all()
        assert rows
        assert [(t, c) for t, c, d in rows if d != "timestamp with time zone"] == []

    async def test_primary_keys_are_uuids_generated_by_the_database(self, migrated_engine):
        async with migrated_engine.connect() as conn:
            for table in EXPECTED_TABLES - {"alembic_version", "workspace_members"}:
                row = (
                    await conn.execute(
                        text(
                            "select data_type, column_default from information_schema.columns "
                            "where table_schema='public' and table_name=:t and column_name='id'"
                        ),
                        {"t": table},
                    )
                ).one()
                assert row.data_type == "uuid" and "uuidv7()" in row.column_default, table

    async def test_email_uniqueness_is_case_insensitive_in_the_database(self, migrated_engine):
        async with migrated_engine.connect() as conn:
            definition = (
                await conn.execute(
                    text("select indexdef from pg_indexes where indexname = 'uq_users_email_lower'")
                )
            ).scalar_one()
        assert "UNIQUE" in definition and "lower" in definition

    async def test_refresh_tokens_are_unique_by_hash(self, migrated_engine):
        async with migrated_engine.connect() as conn:
            definition = (
                await conn.execute(
                    text(
                        "select indexdef from pg_indexes where indexname like 'uq_refresh_tokens%'"
                    )
                )
            ).scalar_one()
        assert "token_hash" in definition

    async def test_downgrade_then_upgrade_round_trips(self, migrated_engine):
        config = Config("alembic.ini")
        await asyncio.to_thread(command.downgrade, config, "base")
        assert await tables(migrated_engine) == {"alembic_version"}
        await asyncio.to_thread(command.upgrade, config, "head")
        assert await tables(migrated_engine) == EXPECTED_TABLES

    async def test_existing_users_are_trusted_as_verified_when_the_column_is_added(
        self, migrated_engine
    ):
        """The email-verification migration must not lock out users who registered before email
        verification existed."""
        config = Config("alembic.ini")
        await asyncio.to_thread(command.downgrade, config, "67ed9e80e344")
        try:
            async with migrated_engine.begin() as conn:
                await conn.execute(
                    text(
                        "insert into users (email, password_hash, name) values ('old@example.com', 'x', 'Old')"
                    )
                )
            await asyncio.to_thread(command.upgrade, config, "head")
            async with migrated_engine.connect() as conn:
                verified = (
                    await conn.execute(
                        text(
                            "select email_verified_at is not null from users where email='old@example.com'"
                        )
                    )
                ).scalar_one()
            assert verified is True
        finally:
            async with migrated_engine.begin() as conn:
                await conn.execute(text("delete from users where email = 'old@example.com'"))


@pytest.fixture
def real_sessions(migrated_engine):
    """Sessions that really commit, on separate connections."""
    return async_sessionmaker(migrated_engine, expire_on_commit=False)


async def cleanup(real_sessions, emails):
    async with real_sessions() as s:
        users = (await s.scalars(select(User).where(User.email.in_(emails)))).all()
        ids = [u.id for u in users]
        workspaces = (
            await s.scalars(
                select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id.in_(ids))
            )
        ).all()
        await s.execute(delete(Workspace).where(Workspace.id.in_(workspaces)))
        await s.execute(delete(User).where(User.id.in_(ids)))
        await s.commit()


class TestConcurrency:
    async def test_simultaneous_draft_creations_all_persist(self, real_sessions):
        email = "concurrent-drafts@example.com"
        async with real_sessions() as s:
            await auth_service.register(s, email, GOOD_PASSWORD, "C")
            await s.commit()
            member = (
                await UserRepository(s).memberships(
                    (await UserRepository(s).get_by_email(email)).id
                )
            )[0]
            user_id, workspace_id = member.user_id, member.workspace_id

        async def make(n: int) -> None:
            async with real_sessions() as s:
                await post_service.create_draft(
                    s, workspace_id, user_id, f"draft {n}", "same instant", []
                )
                await s.commit()

        try:
            await asyncio.gather(*(make(n) for n in range(12)))
            async with real_sessions() as s:
                posts = (
                    await s.scalars(select(Post).where(Post.workspace_id == workspace_id))
                ).all()
            assert len(posts) == 12 and len({p.id for p in posts}) == 12
        finally:
            await cleanup(real_sessions, [email])

    async def test_simultaneous_signups_with_one_email_create_exactly_one_user(self, real_sessions):
        email = "concurrent-signup@example.com"

        async def signup() -> None:
            async with real_sessions() as s:
                await auth_service.register(s, email, GOOD_PASSWORD, "Racer")
                await s.commit()

        try:
            await asyncio.gather(signup(), signup(), signup())  # nobody gets an error
            async with real_sessions() as s:
                users = (await s.scalars(select(User).where(User.email == email))).all()
                workspaces = (
                    await s.scalars(
                        select(WorkspaceMember).where(WorkspaceMember.user_id == users[0].id)
                    )
                ).all()
            assert len(users) == 1 and len(workspaces) == 1
        finally:
            await cleanup(real_sessions, [email])

    async def test_two_refreshes_with_one_token_cannot_both_win(self, real_sessions):
        """The row is locked while being rotated, so exactly one request gets new tokens
        and the other is refused; and the refused one (a race, not an attack) does not
        log the user out."""
        email = "concurrent-refresh@example.com"
        async with real_sessions() as s:
            await auth_service.register(s, email, GOOD_PASSWORD, "R")
            user = await UserRepository(s).get_by_email(email)
            import datetime as dt

            user.email_verified_at = dt.datetime.now(dt.UTC)
            await s.commit()
            issued, _, _ = await auth_service.login(s, email, GOOD_PASSWORD)
            await s.commit()

        async def refresh():
            async with real_sessions() as s:
                try:
                    result = await session_service.rotate(s, issued.refresh_token)
                    await s.commit()
                    return result
                except Unauthorized as e:
                    return e

        try:
            outcomes = await asyncio.gather(refresh(), refresh())
            winners = [o for o in outcomes if not isinstance(o, Unauthorized)]
            assert len(winners) == 1
            async with real_sessions() as s:
                live = (
                    await s.scalars(select(RefreshToken).where(RefreshToken.revoked_at.is_(None)))
                ).all()
            assert len(live) >= 1  # the winner's new token is still good
        finally:
            await cleanup(real_sessions, [email])
