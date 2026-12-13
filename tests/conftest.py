"""Shared fixtures.

Tests run against a real PostgreSQL database (never the app's own): `<SMMS_DB_NAME>_test`.
The schema is built once per session by Alembic, so the migrations are what is tested.
Each test runs inside a transaction that is rolled back afterwards; code under test may
`commit()` freely because those commits only release a savepoint. The API is exercised
through `httpx.AsyncClient`, in process, over a fake HTTPS URL (so Secure cookies work).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio
from dotenv import dotenv_values

# --- environment, before the app is imported -------------------------------------
_dotenv = dotenv_values(".env")
os.environ["SMMS_SECRET_KEY"] = "test-secret-key-for-the-test-suite-only-0123456789"
_base_name = os.environ.get("SMMS_DB_NAME") or _dotenv.get("SMMS_DB_NAME") or "smms"
os.environ["SMMS_DB_NAME"] = _base_name if _base_name.endswith("_test") else f"{_base_name}_test"
for _key in ("DB_USER", "DB_PASSWORD", "DB_HOST", "DB_PORT", "S3_ACCESS_KEY", "S3_SECRET_KEY"):
    name = f"SMMS_{_key}"
    if name not in os.environ and _dotenv.get(name):
        os.environ[name] = str(_dotenv[name])
os.environ.setdefault("SMMS_DB_USER", "smms")
os.environ.setdefault("SMMS_DB_PASSWORD", "smms")
os.environ.setdefault("SMMS_S3_ACCESS_KEY", "test")
os.environ.setdefault("SMMS_S3_SECRET_KEY", "test")
os.environ["SMMS_ENV"] = "development"
os.environ["SMMS_RATE_LIMIT_ENABLED"] = "false"

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker  # noqa: E402

from backend.app.core import db, security  # noqa: E402
from backend.app.core.ratelimit import limiter  # noqa: E402
from backend.app.core.storage import MemoryStorage, set_storage  # noqa: E402
from backend.app.loop import selector_loop_factory  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.repositories.users import UserRepository  # noqa: E402
from backend.app.services import session_service  # noqa: E402


def pytest_asyncio_loop_factories(config: Any, item: Any) -> dict[str, Any]:
    """psycopg's async mode needs a selector event loop, which Windows does not use by
    default (see backend/app/loop.py)."""
    return {"selector": selector_loop_factory}


GOOD_PASSWORD = "correct horse battery staple"
API = "/api/v1"
# Hashing a password takes ~0.1 s on purpose; hash the shared test password only once.
_GOOD_HASH = security.hash_password(GOOD_PASSWORD)


# ---------------------------------------------------------------- database
@pytest_asyncio.fixture(scope="session")
async def migrated_engine() -> AsyncIterator[AsyncEngine]:
    """The test database, rebuilt from scratch by `alembic upgrade head`."""
    from alembic import command
    from alembic.config import Config

    engine = db.get_engine()
    name = engine.url.database
    assert name and name.endswith("_test"), f"refusing to reset non-test database {name!r}"
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(Config("alembic.ini"), "head")
    yield engine
    await db.dispose_engine()


@pytest_asyncio.fixture
async def db_session(migrated_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session inside a transaction that is rolled back at the end of the test.

    The app's own per-request sessions are bound to the same connection, so rows created
    by a request are visible to the test and vice versa."""
    connection = await migrated_engine.connect()
    outer = await connection.begin()
    factory = async_sessionmaker(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )
    db.set_session_factory(factory)
    session = factory()
    yield session
    await session.close()
    await outer.rollback()
    await connection.close()
    db.set_session_factory(None)


# ---------------------------------------------------------------- environment fixtures
@pytest.fixture(autouse=True)
def _memory_storage() -> Any:
    storage = MemoryStorage()
    set_storage(storage)
    yield storage
    set_storage(None)


@pytest.fixture
def storage(_memory_storage: MemoryStorage) -> MemoryStorage:
    return _memory_storage


@pytest.fixture(autouse=True)
def _rate_limits(request: pytest.FixtureRequest) -> Any:
    """Rate limits are off for most tests (they log in constantly); tests marked
    `real_limits` run with them on, as in production."""
    limiter.enabled = request.node.get_closest_marker("real_limits") is not None
    limiter.reset()
    yield
    limiter.enabled = None
    limiter.reset()


@pytest.fixture(autouse=True)
def _captured_links(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[str, str]]]:
    """Links that would be emailed are collected here: {kind: [(email, token), ...]}."""
    sent: dict[str, list[tuple[str, str]]] = {}

    def deliver(kind: str, email: str, path: str, token: str) -> None:
        sent.setdefault(kind, []).append((email, token))

    for module in (
        "backend.app.services.auth_service",
        "backend.app.services.workspace_service",
    ):
        monkeypatch.setattr(f"{module}.deliver_link", deliver)
    return sent


@pytest.fixture
def links(_captured_links: dict[str, list[tuple[str, str]]]) -> dict[str, list[tuple[str, str]]]:
    return _captured_links


# ---------------------------------------------------------------- client
class Client(httpx.AsyncClient):
    """An in-process API client. After each request it makes the test's own session
    forget what it cached, because the request used a different session on the same
    connection and would otherwise look stale."""

    expire: Callable[[], None] | None = None

    async def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
        try:
            return await super().request(*args, **kwargs)
        finally:
            if self.expire:
                self.expire()


@pytest_asyncio.fixture
async def client(db_session: AsyncSession) -> AsyncIterator[Client]:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with Client(transport=transport, base_url="https://test") as c:
        c.expire = db_session.expire_all
        yield c


@dataclass
class Person:
    """A registered, verified user and their personal workspace."""

    user_id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    name: str


@pytest.fixture
def make_user(db_session: AsyncSession) -> Callable[..., Any]:
    """Create a verified user with a personal workspace (they are its Admin)."""
    counter = {"n": 0}

    async def _make(
        email: str | None = None, name: str = "Test User", verified: bool = True
    ) -> Person:
        counter["n"] += 1
        email = email or f"user{counter['n']}@example.com"
        users = UserRepository(db_session)
        user = await users.add(email, _GOOD_HASH, name)
        if verified:
            import datetime as dt

            user.email_verified_at = dt.datetime.now(dt.UTC)
        workspace = await users.create_workspace_for(user, f"{name}'s workspace")
        await db_session.flush()
        return Person(user.id, workspace.id, user.email, user.name)

    return _make


@pytest.fixture
def login_as(client: Client, db_session: AsyncSession) -> Callable[..., Any]:
    """Log a user in without going through /auth/login (which is slow by design).
    Sets the real cookies and the CSRF header, exactly as a login would."""

    async def _login(person: Person, workspace_id: uuid.UUID | None = None) -> Person:
        issued = await session_service.start_session(
            db_session, person.user_id, workspace_id or person.workspace_id
        )
        client.cookies.clear()
        client.cookies.set("smms_access", issued.access_token, path="/api")
        client.cookies.set("smms_refresh", issued.refresh_token, path="/api/v1/auth")
        client.headers["X-CSRF-Token"] = issued.csrf_token
        return person

    return _login


def logged_out(client: Client) -> None:
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)


def principal_of(person: Person, role: str = "Admin") -> Any:
    """The identity a request would carry, for calling services directly."""
    from backend.app.core.principal import Principal

    return Principal(
        user_id=person.user_id,
        workspace_id=person.workspace_id,
        role=role,
        email=person.email,
        name=person.name,
        timezone="UTC",
        access_jti="test",
    )


@pytest.fixture
def force_state(db_session: AsyncSession) -> Callable[..., Any]:
    """Put every target of a post into a given state, as the pipeline would have left it.

    For tests that need "a failed post" without running Kafka. The pipeline itself is
    tested in tests/pipeline."""
    from sqlalchemy import select

    from backend.app.models import Post
    from backend.app.pipeline.queueing import apply_post_status

    async def _force(post_id: Any, status: str, error: str | None = None) -> Any:
        post = (
            await db_session.scalars(
                select(Post).where(Post.id == post_id).execution_options(populate_existing=True)
            )
        ).one()
        await db_session.refresh(post, attribute_names=["targets"])
        for target in post.targets:
            target.status = status
            target.error = error
            target.attempt_count = max(target.attempt_count, 1)
        apply_post_status(post)
        post.message = error
        await db_session.flush()
        return post

    return _force
