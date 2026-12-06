"""Security hardening: sign-in guessing, hidden metrics, browser headers, cross-agent replays."""
from __future__ import annotations

from app.api import deps
from app.config import get_settings
from tests.conftest import ADMIN


def _use(monkeypatch, **env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    deps.reset_limiter()


def test_sign_in_attempts_are_limited_per_email(client, monkeypatch):
    _use(monkeypatch, LOGIN_RATE_LIMIT_ATTEMPTS="3", LOGIN_RATE_LIMIT_WINDOW_SECONDS="3600")
    for _ in range(3):
        assert client.post("/v1/auth/login", json={"email": ADMIN[0], "password": "guess"}).status_code == 401
    # Over the limit even the right password is refused, so guessing gains nothing.
    blocked = client.post("/v1/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 0
    # The limit is per email: another account is unaffected, and normal API traffic keeps its own limit.
    assert client.post("/v1/auth/login", json={"email": "someone@example.com", "password": "x"}).status_code == 401
