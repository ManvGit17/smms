"""The pipeline's rules as pure functions: no database, no clock, no Kafka.

Keeping them pure is what lets the tests state every case exactly.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

IN_FLIGHT_TARGETS = ("pending", "queued", "publishing", "waiting")
DONE_TARGETS = ("published", "failed", "needs_review")


def compute_post_status(target_statuses: Iterable[str]) -> str:
    """The status of a post, worked out from the statuses of its targets.

    While any target is still in flight the post is `publishing` (a worker is on one) or
    `queued` (the rest are queued, waiting for a retry, or not yet sent). Once nothing is
    in flight: `needs_review` if any target needs a person, `published` if all went out,
    `partially_failed` if some did and some did not, otherwise `failed`.
    """
    statuses = list(target_statuses)
    if not statuses:
        return "draft"
    if "publishing" in statuses:
        return "publishing"
    if any(s in IN_FLIGHT_TARGETS for s in statuses):
        return "queued"
    if "needs_review" in statuses:
        return "needs_review"
    if all(s == "published" for s in statuses):
        return "published"
    if any(s == "published" for s in statuses):
        return "partially_failed"
    return "failed"


def backoff_seconds(
    attempts_used: int, schedule: Sequence[int], retry_after: int | None = None
) -> int:
    """How long to wait before the next attempt after `attempts_used` failed ones.

    Walks the schedule (for example 60, 300, 1800 seconds) and repeats its last value.
    If the platform asked for a longer wait, that wins: we never retry sooner than it
    told us to.
    """
    index = min(max(attempts_used, 1) - 1, len(schedule) - 1)
    return max(schedule[index], retry_after or 0)


def out_of_attempts(attempt_count: int, attempts_base: int, max_attempts: int) -> bool:
    """Has this target used its budget? The budget counts from `attempts_base`, so a
    person's manual retry (which moves the base) starts a fresh one."""
    return attempt_count - attempts_base >= max_attempts
