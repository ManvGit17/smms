"""Serving the built frontend (`frontend/dist`) from the API, on the same origin.

One origin means the session cookies and the CSRF header work with no CORS settings at all.
Files under `/assets` have hashed names and are cached for a year; every other path that
is not an API, docs or health route gets `index.html`, so a page can be opened or reloaded
at any address (the browser-side router takes over from there).

The pages carry a strict Content-Security-Policy: scripts only from this origin, plus the
one small inline script in `index.html` (the theme, set before first paint), allowed by its
hash, so a script injected into a page cannot run.
"""

from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from backend.app.core.errors import NotFound

NOT_FRONTEND = ("api/", "docs", "redoc", "openapi.json", "health", "ready")


def _csp(index_html: str) -> str:
    hashes = [
        "'sha256-" + base64.b64encode(hashlib.sha256(m.encode()).digest()).decode() + "'"
        for m in re.findall(r"<script>(.*?)</script>", index_html, flags=re.S)
    ]
    return "; ".join(
        [
            "default-src 'self'",
            f"script-src 'self' {' '.join(hashes)}".strip(),
            "style-src 'self' 'unsafe-inline'",  # components position popups with style attributes
            "img-src 'self' data: blob:",
            "media-src 'self' blob:",
            "connect-src 'self'",
            "font-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            "frame-ancestors 'none'",
        ]
    )


def install_frontend(app: FastAPI, dist: Path) -> bool:
    """Serve `dist` if it has been built. Returns whether it was installed."""
    index = dist / "index.html"
    if not index.is_file():
        return False
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    cached: dict[str, object] = {}

    def page() -> HTMLResponse:
        # Re-read when a new build replaces the file, so a rebuild needs no restart (the
        # hashed asset names change with every build).
        stamp = index.stat().st_mtime_ns
        if cached.get("stamp") != stamp:
            html = index.read_text(encoding="utf-8")
            cached.update(stamp=stamp, html=html, csp=_csp(html))
        return HTMLResponse(
            str(cached["html"]),
            headers={"Cache-Control": "no-cache", "Content-Security-Policy": str(cached["csp"])},
        )

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def frontend(path: str, request: Request) -> Response:
        if path.startswith(NOT_FRONTEND):
            raise NotFound("There is nothing at this address.")
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and dist.resolve() in candidate.parents:
            headers = {"Cache-Control": "public, max-age=3600"}
            return FileResponse(candidate, headers=headers)
        return page()

    return True
