"""Types shared by several endpoints."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Role = Literal["Admin", "Creator", "Analyst", "Client"]
Platform = Literal["Facebook", "Twitter", "Instagram", "LinkedIn", "Mastodon", "Bluesky"]
PostStatus = Literal[
    "draft",
    "scheduled",
    "queued",
    "publishing",
    "published",
    "partially_failed",
    "failed",
    "needs_review",
]
TargetStatus = Literal[
    "pending", "queued", "publishing", "waiting", "published", "failed", "needs_review"
]

# Email addresses are lower-cased and trimmed on the way in, so lookups are exact.
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=255,
        pattern=r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$",
    ),
]
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Token = Annotated[str, StringConstraints(min_length=10, max_length=4096)]


class Schema(BaseModel):
    """Base for response models that are built from ORM objects."""

    model_config = ConfigDict(from_attributes=True)


class Message(Schema):
    message: str


class Page[T](Schema):
    """One page of a list. Pass `next_cursor` back as `?cursor=` to get the next page;
    it is null on the last page."""

    items: list[T]
    next_cursor: str | None = None


class FieldProblem(Schema):
    field: str
    message: str


class ProblemDetails(Schema):
    """An error, in the RFC 9457 "problem details" format (`application/problem+json`)."""

    type: str = Field(examples=["urn:smms:problem:not-found"])
    title: str
    status: int
    detail: str
    instance: str
    request_id: str | None = None
    errors: list[FieldProblem] | None = None


def error_responses(*codes: int) -> dict[int | str, dict[str, object]]:
    """OpenAPI documentation for the error responses an endpoint can return."""
    return {code: {"model": ProblemDetails, "description": _TEXT[code]} for code in codes}


_TEXT = {
    400: "Bad request",
    401: "Not logged in, or the session has expired",
    403: "Not allowed (role, CSRF token or unverified email)",
    404: "Not found (also what another workspace's id looks like)",
    409: "Conflict with the current state",
    413: "Request too large",
    422: "Invalid input",
    429: "Too many requests",
    503: "Service unavailable",
}
