"""Typed application errors and their RFC 9457 "problem details" responses.

Services raise these; the handlers in `install_error_handlers` turn them into
`application/problem+json`. Every error response has the same shape, and unexpected
errors never expose internals.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

PROBLEM_JSON = "application/problem+json"
TYPE_PREFIX = "urn:smms:problem:"


class AppError(Exception):
    status = 500
    slug = "internal-error"
    title = "Internal server error"

    def __init__(self, detail: str | None = None, *, errors: list[dict[str, str]] | None = None):
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        self.errors = errors or []
        self.headers: dict[str, str] = {}
        # (name, path) of cookies the error response should delete. A raised error is
        # turned into a brand-new response, so cookies cannot be set on the original one.
        self.clear_cookies: list[tuple[str, str]] = []


class Unauthorized(AppError):
    status, slug, title = 401, "unauthorized", "Authentication required"


class EmailNotVerified(AppError):
    status, slug, title = 403, "email-not-verified", "Email address not verified"


class Forbidden(AppError):
    status, slug, title = 403, "forbidden", "Not allowed"


class NotFound(AppError):
    status, slug, title = 404, "not-found", "Not found"


class Conflict(AppError):
    status, slug, title = 409, "conflict", "Conflict"


class PayloadTooLarge(AppError):
    status, slug, title = 413, "payload-too-large", "Request too large"


class ValidationFailed(AppError):
    status, slug, title = 422, "validation-failed", "Request could not be processed"


class InvalidToken(ValidationFailed):
    slug, title = "invalid-token", "Link invalid or expired"


class UploadRejected(ValidationFailed):
    slug, title = "upload-rejected", "File not accepted"


class ServiceUnavailable(AppError):
    status, slug, title = 503, "service-unavailable", "Service unavailable"


class TooManyRequests(AppError):
    status, slug, title = 429, "too-many-requests", "Too many requests"

    def __init__(self, retry_after: int):
        super().__init__("Too many attempts. Please wait and try again.")
        self.headers["Retry-After"] = str(max(1, retry_after))


def problem_body(
    request: Request,
    status: int,
    slug: str,
    title: str,
    detail: str,
    errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "type": TYPE_PREFIX + slug,
        "title": title,
        "status": status,
        "detail": detail,
        "instance": request.url.path,
        "request_id": getattr(request.state, "request_id", None),
    }
    if errors:
        body["errors"] = errors
    return body


def _respond(
    body: dict[str, Any],
    headers: dict[str, str] | None = None,
    clear_cookies: list[tuple[str, str]] | None = None,
) -> JSONResponse:
    response = JSONResponse(
        body, status_code=body["status"], media_type=PROBLEM_JSON, headers=headers or {}
    )
    for name, path in clear_cookies or []:
        response.delete_cookie(name, path=path)
    return response


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError) -> JSONResponse:
        body = problem_body(request, exc.status, exc.slug, exc.title, exc.detail, exc.errors)
        return _respond(body, exc.headers, exc.clear_cookies)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(part) for part in e["loc"] if part not in ("body",)),
                "message": str(e["msg"]),
            }
            for e in exc.errors()
        ]
        body = problem_body(
            request, 422, "validation-failed", "Request could not be processed",
            "One or more fields are invalid.", errors,
        )  # fmt: skip
        return _respond(body)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        titles = {404: "Not found", 405: "Method not allowed", 401: "Authentication required"}
        title = titles.get(exc.status_code, "Request failed")
        slug = title.lower().replace(" ", "-")
        detail = "The requested resource does not exist." if exc.status_code == 404 else title
        # Keep headers such as `Allow` on a 405.
        headers = {k: v for k, v in (exc.headers or {}).items()}
        return _respond(problem_body(request, exc.status_code, slug, title, detail), headers)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        # The details go to the log, with the request id; the client sees nothing internal.
        logger.exception("unhandled error (request %s)", getattr(request.state, "request_id", "?"))
        body = problem_body(
            request, 500, "internal-error", "Internal server error",
            "Something went wrong. Please try again.",
        )  # fmt: skip
        return _respond(body)
