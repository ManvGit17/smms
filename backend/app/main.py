"""The FastAPI application.

Run with:  uv run uvicorn backend.app.main:app --port 8000
Interactive documentation is at /docs and the machine-readable spec at /openapi.json.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy import text

from backend.app.api.routers import accounts, auth, media, posts, users, workspaces
from backend.app.core import db
from backend.app.core.errors import (
    PROBLEM_JSON,
    PayloadTooLarge,
    ServiceUnavailable,
    install_error_handlers,
    problem_body,
)
from backend.app.core.settings import MAX_UPLOAD_BYTES, get_settings

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
# Multipart framing adds a little to the files themselves.
MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 64 * 1024

TAGS = [
    {"name": "auth", "description": "Sign-up, login, sessions and passwords."},
    {"name": "users", "description": "Your own profile."},
    {"name": "workspaces", "description": "Workspaces, members, roles and invitations."},
    {"name": "accounts", "description": "Connected social accounts."},
    {"name": "posts", "description": "Drafts, scheduling, publishing and media."},
    {"name": "media", "description": "Download uploaded files."},
    {"name": "health", "description": "Liveness and readiness."},
]

DESCRIPTION = """
Backend for SMMS, a social media management tool.

**Authentication.** `POST /api/v1/auth/login` sets httpOnly session cookies. For every
request that changes data (POST, PUT, PATCH, DELETE) also send the `csrf_token` from the
login response in an `X-CSRF-Token` header; use the *Authorize* button for it here.

**Errors** are `application/problem+json` (RFC 9457) with a `type`, `title`, `status`,
`detail`, `instance` and `request_id`; validation errors add a list of `errors`.

**Lists** are paginated with a cursor: pass a page's `next_cursor` as `?cursor=`.

**Times** are UTC. Send times with an offset, e.g. `2026-12-01T10:00:00+05:30`.
"""


def _operation_id(route: APIRoute) -> str:
    """Stable ids like `posts_schedule_post`, which a generated client turns into method names."""
    return f"{route.tags[0]}_{route.name}" if route.tags else route.name


class Health(BaseModel):
    status: str


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    get_settings()  # validate every setting now, so a bad .env stops startup
    yield
    await db.dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(
        title="SMMS API",
        version="0.3.0",
        description=DESCRIPTION,
        openapi_tags=TAGS,
        generate_unique_id_function=_operation_id,
        lifespan=lifespan,
    )
    install_error_handlers(app)
    # Text compresses well.
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # A fresh id per request (never taken from the client, so it cannot be forged
        # into logs); it appears in the response header and in every error body.
        req_id = uuid.uuid4().hex
        request.state.request_id = req_id
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BODY_BYTES:
            error = PayloadTooLarge("The request is too large.")
            body = problem_body(request, error.status, error.slug, error.title, error.detail)
            response: Response = JSONResponse(body, status_code=413, media_type=PROBLEM_JSON)
        else:
            response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        # Account data must not be kept by shared caches; files set their own policy.
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    for router in (
        auth.router,
        users.router,
        workspaces.router,
        accounts.router,
        posts.router,
        media.router,
    ):
        app.include_router(router, prefix=API_PREFIX)

    @app.get("/health", response_model=Health, tags=["health"], summary="Is the process up?")
    async def health() -> Health:
        return Health(status="ok")

    @app.get(
        "/ready",
        response_model=Health,
        tags=["health"],
        summary="Can it reach its database?",
        responses={503: {"description": "The database cannot be reached."}},
    )
    async def ready() -> Health:
        try:
            async with db.get_session_factory()() as session:
                await session.execute(text("select 1"))
        except Exception as e:
            logger.exception("readiness check failed")
            raise ServiceUnavailable("The database cannot be reached.") from e
        return Health(status="ready")

    return app


app = create_app()
