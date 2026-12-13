"""Links that would be emailed are logged only in development, never in production."""

import logging
from types import SimpleNamespace

import pytest

from backend.app.services import notifications


def settings(development: bool):
    return SimpleNamespace(is_development=development, public_url="https://app.example.test/")


def test_in_development_the_full_link_is_logged_so_the_flow_can_be_completed(monkeypatch, caplog):
    monkeypatch.setattr(notifications, "get_settings", lambda: settings(True))
    caplog.set_level(logging.INFO)
    notifications.deliver_link("Password reset", "u@example.com", "reset-password", "TOKEN123")
    assert "https://app.example.test/reset-password?token=TOKEN123" in caplog.text
    assert "u@example.com" in caplog.text and "DEV ONLY" in caplog.text


@pytest.mark.parametrize("kind", ["Password reset", "Email verification", "Workspace invitation"])
def test_in_production_the_token_is_never_written_anywhere(monkeypatch, caplog, kind):
    """These links grant access to an account, so they must not end up in log files."""
    monkeypatch.setattr(notifications, "get_settings", lambda: settings(False))
    caplog.set_level(logging.DEBUG)
    notifications.deliver_link(kind, "u@example.com", "reset-password", "SECRET-TOKEN-VALUE")
    assert "SECRET-TOKEN-VALUE" not in caplog.text
    assert "reset-password" not in caplog.text and "token=" not in caplog.text
    assert kind in caplog.text  # it still says something happened
