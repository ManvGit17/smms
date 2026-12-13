"""Cursor (keyset) pagination.

A cursor is an opaque string that records where the previous page ended: the sort value
and the row id of its last item. The next page asks for rows strictly after that point,
so pages stay correct when rows are added or deleted in between, and equal sort values
(ties) are ordered by id, so no row is skipped or repeated.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import uuid

from backend.app.core.errors import ValidationFailed

DEFAULT_LIMIT = 25
MAX_LIMIT = 100


def encode_cursor(sort: str, value: dt.datetime, row_id: uuid.UUID) -> str:
    raw = json.dumps({"s": sort, "v": value.isoformat(), "i": str(row_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def decode_cursor(cursor: str, sort: str) -> tuple[dt.datetime, uuid.UUID]:
    """The (sort value, id) a cursor points at. A malformed cursor, or one made for a
    different sort order, is a client error, never a server error."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
        if data["s"] != sort:
            raise ValueError("cursor belongs to a different sort order")
        value = dt.datetime.fromisoformat(data["v"])
        if value.tzinfo is None:
            raise ValueError("naive time")
        return value, uuid.UUID(data["i"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
        raise ValidationFailed(
            "The cursor is not valid.", errors=[{"field": "cursor", "message": "invalid cursor"}]
        ) from e
