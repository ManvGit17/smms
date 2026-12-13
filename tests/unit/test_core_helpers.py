"""Upload sniffing, cursors, settings, the rate limiter and the permission table."""

import datetime as dt
import os
import pathlib
import re
import uuid

import pytest
from pydantic import ValidationError

from backend.app.core import permissions
from backend.app.core.errors import TooManyRequests, ValidationFailed
from backend.app.core.media_types import extension_matches, sniff
from backend.app.core.pagination import decode_cursor, encode_cursor
from backend.app.core.ratelimit import RateLimiter
from backend.app.core.settings import Settings
from backend.app.services.post_service import safe_filename

UTC = dt.UTC


class TestMediaTypes:
    def test_magic_bytes(self):
        assert sniff(b"\xff\xd8\xff\xe0" + b"\x00" * 28) == "jpeg"
        assert sniff(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24) == "png"
        assert sniff(b"GIF89a" + b"\x00" * 26) == "gif"
        assert sniff(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 20) == "webp"
        assert sniff(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 20) == "mp4"
        assert sniff(b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 20) == "mov"
        assert sniff(b"\x1a\x45\xdf\xa3" + b"\x00" * 28) == "webm"

    def test_disallowed_content(self):
        assert sniff(b"<html><script>alert(1)</script></html>") is None
        assert sniff(b"<svg xmlns='http://www.w3.org/2000/svg'/>") is None
        assert sniff(b"") is None

    def test_extension_must_agree_with_content(self):
        assert extension_matches("a.jpg", "jpeg") and extension_matches("a.JPEG", "jpeg")
        assert not extension_matches("a.png", "jpeg")
        assert not extension_matches("a.html", "jpeg")
        assert not extension_matches("noextension", "jpeg")

    @pytest.mark.parametrize(
        "name, expected",
        [
            ("photo.jpg", "photo.jpg"),
            ("../../etc/passwd", "passwd"),
            ("C:\\Users\\me\\cat.png", "cat.png"),
            ("sp ace & <b>.jpg", "sp_ace_b.jpg"),
            ("", "file"),
            ("....", "file"),
            ("é.jpg", "file.jpg"),
            ("archive.tar.gz", "archive.tar.gz"),
            ("noext", "noext"),
            (".hidden", "file.hidden"),
        ],
    )
    def test_safe_filename(self, name, expected):
        assert safe_filename(name) == expected


class TestCursors:
    def test_round_trip(self):
        when, row = dt.datetime(2026, 11, 24, 10, 0, 0, 123456, tzinfo=UTC), uuid.uuid4()
        cursor = encode_cursor("created_desc", when, row)
        assert decode_cursor(cursor, "created_desc") == (when, row)

    @pytest.mark.parametrize("bad", ["", "not-base64!!", "e30", "bm90IGpzb24"])
    def test_garbage_is_a_client_error(self, bad):
        with pytest.raises(ValidationFailed):
            decode_cursor(bad, "created_desc")

    def test_a_cursor_for_another_sort_order_is_refused(self):
        cursor = encode_cursor("created_desc", dt.datetime.now(UTC), uuid.uuid4())
        with pytest.raises(ValidationFailed):
            decode_cursor(cursor, "scheduled_asc")

    def test_naive_time_is_refused(self):
        cursor = encode_cursor("created_desc", dt.datetime(2026, 1, 1), uuid.uuid4())
        with pytest.raises(ValidationFailed):
            decode_cursor(cursor, "created_desc")


class TestSettings:
    BASE = {
        "SMMS_SECRET_KEY": "abcdefgh" * 5,
        "SMMS_DB_USER": "u",
        "SMMS_DB_PASSWORD": "p@ss/w:rd#",
        "SMMS_DB_NAME": "db",
        "SMMS_S3_ACCESS_KEY": "a",
        "SMMS_S3_SECRET_KEY": "s",
    }

    def _settings(self, monkeypatch, **overrides):
        for key in [k for k in os.environ if k.startswith("SMMS_")]:
            monkeypatch.delenv(key, raising=False)
        for key, value in {**self.BASE, **overrides}.items():
            if value is None:
                monkeypatch.delenv(key, raising=False)
            else:
                monkeypatch.setenv(key, value)
        return Settings(_env_file=None)

    def test_valid_settings_load(self, monkeypatch):
        s = self._settings(monkeypatch)
        assert s.env == "production" and s.cookie_secure is True and s.rate_limit_enabled is True

    @pytest.mark.parametrize("secret", [None, "", "short", "a" * 40, "ab" * 3])
    def test_missing_short_or_placeholder_secret_is_refused(self, monkeypatch, secret):
        with pytest.raises(ValidationError):
            self._settings(monkeypatch, SMMS_SECRET_KEY=secret)

    @pytest.mark.parametrize(
        "missing", ["SMMS_DB_USER", "SMMS_DB_PASSWORD", "SMMS_DB_NAME", "SMMS_S3_ACCESS_KEY"]
    )
    def test_required_values(self, monkeypatch, missing):
        with pytest.raises(ValidationError) as e:
            self._settings(monkeypatch, **{missing: None})
        assert missing.removeprefix("SMMS_").lower() in str(e.value)

    def test_unknown_environment_is_refused(self, monkeypatch):
        with pytest.raises(ValidationError):
            self._settings(monkeypatch, SMMS_ENV="staging")

    def test_database_url_quotes_special_characters_and_hides_the_password(self, monkeypatch):
        url = self._settings(monkeypatch).database_url()
        assert url.password == "p@ss/w:rd#"
        assert "p@ss" not in repr(url) and url.drivername == "postgresql+psycopg"

    def test_secrets_are_not_shown_in_repr(self, monkeypatch):
        assert "p@ss/w:rd#" not in repr(self._settings(monkeypatch))


class TestRateLimiter:
    async def test_blocks_after_the_limit_then_reports_when_to_retry(self):
        limiter = RateLimiter()
        limiter.enabled = True
        for _ in range(3):
            await limiter.hit("k", 3, 60)
        with pytest.raises(TooManyRequests) as e:
            await limiter.hit("k", 3, 60)
        assert 1 <= int(e.value.headers["Retry-After"]) <= 61

    async def test_keys_are_independent(self):
        limiter = RateLimiter()
        limiter.enabled = True
        for _ in range(3):
            await limiter.hit("a", 3, 60)
        await limiter.hit("b", 3, 60)

    async def test_window_expires(self, monkeypatch):
        limiter = RateLimiter()
        limiter.enabled = True
        clock = {"t": 1000.0}
        monkeypatch.setattr("backend.app.core.ratelimit.time.monotonic", lambda: clock["t"])
        for _ in range(3):
            await limiter.hit("k", 3, 60)
        clock["t"] += 61
        await limiter.hit("k", 3, 60)

    async def test_can_be_switched_off(self):
        limiter = RateLimiter()
        limiter.enabled = False
        for _ in range(50):
            await limiter.hit("k", 1, 60)


class TestPermissionTable:
    def test_every_role_is_defined(self):
        assert set(permissions.ROLE_PERMISSIONS) == set(permissions.ALL_ROLES)

    def test_every_permission_has_a_label(self):
        assert set(permissions.ACTION_LABELS) == set(permissions.Permission)

    def test_admin_can_do_everything_and_clients_only_look(self):
        assert permissions.ROLE_PERMISSIONS["Admin"] == frozenset(permissions.Permission)
        assert permissions.ROLE_PERMISSIONS["Client"] == {permissions.Permission.VIEW_WORKSPACE}

    def test_unknown_role_has_no_permissions(self):
        assert not permissions.has_permission("Owner", permissions.Permission.VIEW_WORKSPACE)

    def test_the_document_shows_exactly_this_table(self):
        """docs/permissions.md must contain the table rendered from the code."""
        text = pathlib.Path("docs/permissions.md").read_text(encoding="utf-8")
        match = re.search(r"<!-- table:start -->\n(.*?)\n<!-- table:end -->", text, re.S)
        assert match, "docs/permissions.md needs the table:start / table:end markers"
        assert match.group(1).strip() == permissions.render_table()
