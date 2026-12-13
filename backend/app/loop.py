"""Event loop factory for running on Windows.

psycopg's async mode needs a selector-based event loop, but on Windows Python (and
uvicorn) default to the proactor loop. Start the server with:

    uv run uvicorn backend.app.main:app --loop backend.app.loop:selector_loop_factory

On Linux and in Docker the default loop already works and this is not needed.
"""

from __future__ import annotations

import asyncio
import selectors


def selector_loop_factory() -> asyncio.AbstractEventLoop:
    return asyncio.SelectorEventLoop(selectors.SelectSelector())
