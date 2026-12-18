"""Serving the built web interface from the API."""

import base64
import hashlib

import httpx
import pytest
from fastapi import FastAPI

from backend.app.core.errors import install_error_handlers
from backend.app.web import install_frontend

SCRIPT = "document.documentElement.dataset.theme='dark'"
INDEX = f"<!doctype html><html><head><script>{SCRIPT}</script></head><body><div id=root></div></body></html>"


@pytest.fixture
async def site(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    assert install_frontend(app, dist) is True
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as client:
        yield client


async def test_nothing_is_served_when_the_frontend_is_not_built(tmp_path):
    assert install_frontend(FastAPI(), tmp_path / "missing") is False


async def test_any_page_address_gets_the_app_with_a_strict_policy(site):
    for path in ("/", "/queue", "/posts/123", "/anything/else"):
        response = await site.get(path)
        assert response.status_code == 200 and "id=root" in response.text
        assert response.headers["cache-control"] == "no-cache"
        csp = response.headers["content-security-policy"]
        digest = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
        assert f"'sha256-{digest}'" in csp  # only this inline script may run
        assert (
            "script-src 'self' 'sha256-" in csp
            and "'unsafe-inline'" not in csp.split("style-src")[0]
        )
        assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp


async def test_hashed_assets_and_plain_files_are_served(site):
    assert (await site.get("/assets/app-abc123.js")).text == "console.log(1)"
    assert (await site.get("/favicon.svg")).text == "<svg/>"


async def test_api_health_and_unknown_api_paths_are_not_the_page(site):
    assert (await site.get("/health")).json() == {"status": "ok"}
    response = await site.get("/api/v1/nothing-here")
    assert response.status_code == 404 and response.headers["content-type"].startswith(
        "application/problem+json"
    )


async def test_a_path_cannot_climb_out_of_the_folder(site):
    for path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt", "/assets/..%2f..%2fsecret.txt"):
        response = await site.get(path)
        assert response.text != "secret"  # the file outside the folder is never returned
